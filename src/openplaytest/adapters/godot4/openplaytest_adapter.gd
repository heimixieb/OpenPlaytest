extends Node
## Autoload bridge for openplaytest-rpc/1.1.

const PORT := 19731
const MAX_LINE := 4 * 1024 * 1024
const MAX_PEERS := 16
const MAX_ERRORS := 256
const MAX_UNAUTHENTICATED := 4
const PRE_AUTH_LINE := 64 * 1024
const PRE_AUTH_MS := 3000
const IDLE_MS := 10000
const FRAME_BYTES := 256 * 1024
const FRAME_REQUESTS := 8
const FRAME_USEC := 2000
const MAX_CAPTURE_SIDE := 960
const MAX_SOURCE_PIXELS := 16 * 1024 * 1024
const MAX_LOG_FIELD_BYTES := 4096
const MAX_LOG_BYTES := 2 * 1024 * 1024
const LOG_BATCH_BYTES := 512 * 1024
const OVERSIZED_REPLY := '{"id":null,"ok":false,"error":"Response exceeds max message size"}\n'

var _server := TCPServer.new()
var _peers: Array[Dictionary] = []
var _actions: Dictionary = {}
var _errors: Array[Dictionary] = []
var _error_sizes: Array[int] = []
var _error_bytes := 0
var _token := PackedByteArray()
var _capturing := false
var _quit_requested := false


func _ready() -> void:
	set_process(false)
	if not OS.is_debug_build() or OS.get_environment("OPENPLAYTEST_ADAPTER_ENABLED") != "1":
		return
	_token = OS.get_environment("OPENPLAYTEST_ADAPTER_TOKEN").to_utf8_buffer()
	if _token.is_empty():
		push_warning("OpenPlaytest adapter requires a non-empty OPENPLAYTEST_ADAPTER_TOKEN.")
		return
	var port := PORT
	var port_override := OS.get_environment("OPENPLAYTEST_ADAPTER_PORT")
	if not port_override.is_empty():
		port = 0
		for index in range(port_override.length()):
			var digit := port_override.unicode_at(index) - 48
			if digit < 0 or digit > 9:
				port = 0
				break
			port = port * 10 + digit
			if port > 65535:
				break
		if port < 1 or port > 65535:
			push_error("Invalid OPENPLAYTEST_ADAPTER_PORT; expected a port from 1 to 65535.")
			return
	if _server.listen(port, "127.0.0.1") != OK:
		push_warning("OpenPlaytest could not bind its loopback port.")
		return
	set_process(true)


func _exit_tree() -> void:
	for entry in _peers:
		entry.peer.disconnect_from_host()
	_peers.clear()
	_server.stop()


func _process(_delta: float) -> void:
	var now := Time.get_ticks_msec()
	for index in range(_peers.size() - 1, -1, -1):
		var entry := _peers[index]
		if now - int(entry.last_activity_ms) >= IDLE_MS or (not entry.authenticated and now - int(entry.connected_ms) >= PRE_AUTH_MS) or (not entry.output.is_empty() and now - int(entry.output_started_ms) >= IDLE_MS):
			entry.peer.disconnect_from_host()
			_peers.remove_at(index)

	var unauthenticated := 0
	for entry in _peers:
		if not entry.authenticated:
			unauthenticated += 1
	for attempt in range(MAX_PEERS):
		if not _server.is_connection_available():
			break
		var peer := _server.take_connection()
		if peer == null:
			break
		if _peers.size() >= MAX_PEERS or unauthenticated >= MAX_UNAUTHENTICATED:
			peer.disconnect_from_host()
			continue
		peer.set_no_delay(true)
		_peers.append({
			"peer": peer, "buffer": PackedByteArray(), "scanned": 0,
			"output": PackedByteArray(), "sent": 0, "output_started_ms": 0,
			"connected_ms": now, "last_activity_ms": now, "authenticated": false,
			"quit_after_reply": false,
		})
		unauthenticated += 1

	var budget := {"bytes": FRAME_BYTES, "requests": FRAME_REQUESTS}
	var deadline := Time.get_ticks_usec() + FRAME_USEC
	for attempt in range(_peers.size()):
		if Time.get_ticks_usec() >= deadline or budget.bytes <= 0:
			break
		var entry: Dictionary = _peers.pop_front()
		if _poll_peer(entry, budget) and _server.is_listening():
			_peers.append(entry)
		else:
			entry.peer.disconnect_from_host()
		if _quit_requested:
			get_tree().quit()
			return
		if not _server.is_listening():
			return


func _poll_peer(entry: Dictionary, budget: Dictionary) -> bool:
	var peer: StreamPeerTCP = entry.peer
	if peer.poll() != OK or peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		return false

	# Keep one queued response per peer and resume reads only after it is sent.
	var output: PackedByteArray = entry.output
	if not output.is_empty():
		var end := mini(output.size(), int(entry.sent) + mini(int(budget.bytes), 65536))
		var sent := peer.put_partial_data(output.slice(entry.sent, end))
		if sent[0] != OK:
			return false
		if sent[1] > 0:
			entry.sent += sent[1]
			budget.bytes -= sent[1]
			entry.last_activity_ms = Time.get_ticks_msec()
		if entry.sent == output.size():
			entry.output = PackedByteArray()
			entry.sent = 0
			if entry.quit_after_reply:
				_quit_requested = true
		return true

	if budget.requests <= 0:
		return true
	var buffer: PackedByteArray = entry.buffer
	var limit := MAX_LINE if entry.authenticated else PRE_AUTH_LINE
	var count := mini(peer.get_available_bytes(), mini(16384, mini(int(budget.bytes), limit - buffer.size())))
	if count > 0:
		var packet := peer.get_partial_data(count)
		if packet[0] != OK:
			return false
		buffer.append_array(packet[1])
		budget.bytes -= packet[1].size()
		if not packet[1].is_empty():
			entry.last_activity_ms = Time.get_ticks_msec()
	var newline := buffer.find(10, entry.scanned)
	if newline == -1:
		entry.buffer = buffer
		entry.scanned = buffer.size()
		return buffer.size() < limit
	entry.buffer = buffer.slice(newline + 1)
	entry.scanned = 0
	budget.requests -= 1
	var reply := _dispatch(buffer.slice(0, newline).get_string_from_utf8(), entry)
	var payload := (JSON.stringify(reply) + "\n").to_utf8_buffer()
	if payload.size() > MAX_LINE:
		payload = OVERSIZED_REPLY.to_utf8_buffer()
	if payload.size() > MAX_LINE:
		return false
	entry.output = payload
	entry.output_started_ms = Time.get_ticks_msec()
	return true


func _constant_time_equals(expected: PackedByteArray, supplied: PackedByteArray) -> bool:
	var difference := expected.size() ^ supplied.size()
	for index in range(expected.size()):
		var value := supplied[index] if index < supplied.size() else 0
		difference |= expected[index] ^ value
	return difference == 0


func _bounded_log_field(value: String) -> String:
	var bytes := value.substr(0, MAX_LOG_FIELD_BYTES).to_utf8_buffer()
	if bytes.size() <= MAX_LOG_FIELD_BYTES:
		return value.substr(0, MAX_LOG_FIELD_BYTES)
	var end := MAX_LOG_FIELD_BYTES
	while (bytes[end] & 0xc0) == 0x80:
		end -= 1
	return bytes.slice(0, end).get_string_from_utf8()


func register_action(action: String, callback: Callable) -> void:
	_actions[action] = callback


func record_error(message: String, stack: String = "") -> void:
	if not is_processing():
		return
	message = _bounded_log_field(message)
	stack = _bounded_log_field(stack)
	var event := {
		"ts": Time.get_unix_time_from_system(), "source": "client", "level": "ERROR",
		"message": message, "stack": stack, "raw_line": message,
	}
	var size := JSON.stringify(event).to_utf8_buffer().size() + 1
	while _errors.size() >= MAX_ERRORS or _error_bytes + size > MAX_LOG_BYTES:
		_errors.pop_front()
		_error_bytes -= _error_sizes.pop_front()
	_errors.append(event)
	_error_sizes.append(size)
	_error_bytes += size


func _drain_errors(id: String) -> Dictionary:
	var pending: Array[Dictionary] = []
	var size := 0
	for index in range(_errors.size()):
		if size + _error_sizes[index] > LOG_BATCH_BYTES:
			break
		size += _error_sizes[index]
		pending.append(_errors[index])
	var reply := _reply(id, {"errors": pending})
	if (JSON.stringify(reply) + "\n").to_utf8_buffer().size() > MAX_LINE:
		return _reply(null, null, "Response exceeds max message size")
	_errors = _errors.slice(pending.size())
	_error_sizes = _error_sizes.slice(pending.size())
	_error_bytes -= size
	return reply


func _reply(id: Variant, result: Variant, error: Variant = null) -> Dictionary:
	return {"id": id, "ok": error == null, "result": result, "error": error}


func _dispatch(line: String, entry: Dictionary) -> Dictionary:
	var json := JSON.new()
	if json.parse(line) != OK or not json.data is Dictionary:
		return _reply(null, null, "Invalid JSON request")
	var request: Dictionary = json.data
	var id: Variant = request.get("id")
	var method: Variant = request.get("method")
	var params: Variant = request.get("params", {})
	if not id is String or id.to_utf8_buffer().size() > 128:
		return _reply(null, null, "Invalid request ID")
	var supplied_token: Variant = request.get("token")
	if not supplied_token is String or not _constant_time_equals(_token, supplied_token.to_utf8_buffer()):
		return _reply(id, null, "Invalid token")
	entry.authenticated = true
	if not method is String or not params is Dictionary:
		return _reply(id, null, "Expected a method and parameter object")
	var scene := get_tree().current_scene
	match method:
		"ping":
			return _reply(id, {
				"pong": true, "pid": OS.get_process_id(), "engine": "godot4",
				"protocol_version": "1.1",
				"capabilities": [
					"get_state", "dump_ui", "invoke_action", "drain_errors",
					"get_frame_stats", "reload_or_relogin", "shutdown",
					"capture_frame", "set_time_scale",
				],
				"ts": Time.get_unix_time_from_system(),
			})
		"get_state":
			return _reply(id, {
				"ts": Time.get_unix_time_from_system(),
				"scene": String(scene.name) if scene != null else "",
				"fps": Engine.get_frames_per_second(),
				"memory_mb": Performance.get_monitor(Performance.MEMORY_STATIC) / 1048576.0,
				"active_panels": [], "extra": {},
			})
		"dump_ui":
			var elements: Array[Dictionary] = []
			var max_depth: Variant = params.get("max_depth", 6)
			if not (max_depth is float or max_depth is int) or not is_finite(float(max_depth)):
				return _reply(id, null, "Expected a finite numeric max_depth")
			_collect_controls(scene, int(clampf(float(max_depth), 0.0, 64.0)), elements)
			return _reply(id, {"elements": elements})
		"invoke_action":
			return _reply(id, _invoke(scene, params))
		"drain_errors":
			return _drain_errors(id)
		"get_frame_stats":
			var viewport := get_viewport()
			var size := Vector2.ZERO
			if viewport != null:
				size = viewport.get_visible_rect().size
			return _reply(id, {
				"ts": Time.get_unix_time_from_system(),
				"width": int(size.x),
				"height": int(size.y),
				"fps": Engine.get_frames_per_second(),
			})
		"capture_frame":
			if _capturing:
				return _reply(id, null, "Capture already in progress")
			_capturing = true
			var capture_reply := _capture_frame(id, params)
			_capturing = false
			return capture_reply
		"set_time_scale":
			var scale: Variant = params.get("scale")
			if not (scale is int or scale is float) or not is_finite(float(scale)):
				return _reply(id, null, "Expected a finite scale")
			Engine.time_scale = clamp(float(scale), 0.05, 20.0)
			return _reply(id, {"ok": true, "scale": Engine.time_scale})
		"reload_or_relogin":
			var err := get_tree().reload_current_scene()
			return _reply(id, {
				"ok": err == OK,
				"detail": "Reloaded current scene" if err == OK else "Reload failed",
			})
		"shutdown":
			entry.quit_after_reply = true
			return _reply(id, {"ok": true})
	return _reply(id, null, "Unknown method")


func _capture_frame(id: String, params: Dictionary) -> Dictionary:
	var max_width: Variant = params.get("max_width", 960)
	if not (max_width is int or max_width is float) or not is_finite(float(max_width)) or max_width < 1 or floor(float(max_width)) != float(max_width):
		return _reply(id, null, "Expected a positive integer max_width")
	if params.get("format", "png") != "png":
		return _reply(id, null, "Only PNG capture is supported")
	if DisplayServer.get_name() == "headless" or get_viewport() == null:
		return _reply(id, null, "Viewport capture unavailable")
	var texture := get_viewport().get_texture()
	if texture == null:
		return _reply(id, null, "Viewport texture unavailable")
	if texture.get_width() * texture.get_height() > MAX_SOURCE_PIXELS:
		return _reply(id, null, "Viewport exceeds capture pixel budget")
	var image := texture.get_image()
	if image == null or image.is_empty():
		return _reply(id, null, "Viewport capture unavailable")
	var factor := minf(1.0, minf(minf(float(max_width), MAX_CAPTURE_SIDE) / image.get_width(),
		float(MAX_CAPTURE_SIDE) / image.get_height()))
	var target_width := maxi(1, int(floor(image.get_width() * factor)))
	var target_height := maxi(1, int(floor(image.get_height() * factor)))
	if target_width != image.get_width() or target_height != image.get_height():
		image.resize(target_width, target_height, Image.INTERPOLATE_BILINEAR)
	image.convert(Image.FORMAT_RGB8)
	var png := image.save_png_to_buffer()
	if png.is_empty():
		return _reply(id, null, "PNG encoding failed")
	return _reply(id, {
		"width": image.get_width(), "height": image.get_height(),
		"format": "png", "data_b64": Marshalls.raw_to_base64(png),
	})


func _control_id(control: Control) -> String:
	return String(control.get_meta("openplaytest_id", control.get_path()))


func _collect_controls(node: Node, depth: int, output: Array[Dictionary]) -> void:
	if node == null or depth == 0:
		return
	if node is Control:
		var control := node as Control
		var rect := control.get_global_rect()
		var children: Array[Dictionary] = []
		for child in node.get_children():
			_collect_controls(child, depth - 1, children)
		output.append({
			"id": _control_id(control), "role": _role(control), "name": String(control.name),
			"text": String(control.get("text")) if "text" in control else "",
			"visible": control.is_visible_in_tree(),
			"enabled": not (control is BaseButton and control.disabled),
			"bounds": [int(rect.position.x), int(rect.position.y), int(rect.size.x), int(rect.size.y)],
			"children": children,
		})
	else:
		for child in node.get_children():
			_collect_controls(child, depth, output)


func _role(control: Control) -> String:
	if control is BaseButton:
		return "toggle" if control.toggle_mode else "button"
	if control is Label or control is RichTextLabel:
		return "label"
	if control is LineEdit or control is TextEdit:
		return "input"
	if control is ItemList:
		return "list"
	if control is Panel or control is PanelContainer:
		return "panel"
	return "unknown"


func _find_button(node: Node, id: String) -> BaseButton:
	if node == null:
		return null
	var candidate := node as BaseButton
	if candidate != null and _control_id(candidate) == id:
		return candidate
	for child in node.get_children():
		var button := _find_button(child, id)
		if button != null:
			return button
	return null


func _invoke(scene: Node, params: Dictionary) -> Dictionary:
	var action := String(params.get("action", ""))
	if _actions.has(action):
		var callback: Callable = _actions[action]
		if callback.is_valid():
			var result: Variant = callback.call(params)
			if result is Dictionary:
				return result
			return {"ok": false, "detail": "Action callback must return a Dictionary"}
	if action == "click":
		var button := _find_button(scene, String(params.get("target_id", "")))
		if button != null and button.is_visible_in_tree() and not button.disabled:
			if button.toggle_mode:
				button.button_pressed = not button.button_pressed
			button.pressed.emit()
			return {"ok": true, "detail": "Pressed " + String(button.name)}
	return {"ok": false, "detail": "Unsupported action or target"}
