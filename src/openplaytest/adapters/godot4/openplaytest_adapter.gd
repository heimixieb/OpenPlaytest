extends Node
## Autoload bridge for openplaytest-rpc/1.1.

const PORT := 19731
const MAX_LINE := 4 * 1024 * 1024
const MAX_PEERS := 16
const MAX_ERRORS := 256

var _server := TCPServer.new()
var _peers: Array[Dictionary] = []
var _actions: Dictionary = {}
var _errors: Array[Dictionary] = []
var _token := ""
var _quit_requested := false


func _ready() -> void:
	set_process(false)
	if not OS.is_debug_build() or OS.get_environment("OPENPLAYTEST_ADAPTER_ENABLED") != "1":
		return
	_token = OS.get_environment("OPENPLAYTEST_ADAPTER_TOKEN")
	if _token.is_empty():
		push_warning("OpenPlaytest adapter requires a non-empty OPENPLAYTEST_ADAPTER_TOKEN.")
		return
	var port := PORT
	var port_override := OS.get_environment("OPENPLAYTEST_ADAPTER_PORT").strip_edges()
	if port_override.is_valid_int():
		var digits := port_override.lstrip("+0")
		if digits.length() <= 5:
			var parsed_port := digits.to_int()
			if parsed_port >= 1 and parsed_port <= 65535:
				port = parsed_port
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
	while _peers.size() < MAX_PEERS and _server.is_connection_available():
		var peer := _server.take_connection()
		peer.set_no_delay(true)
		_peers.append({"peer": peer, "buffer": PackedByteArray()})

	for index in range(_peers.size() - 1, -1, -1):
		if not _poll_peer(_peers[index]):
			_peers[index].peer.disconnect_from_host()
			_peers.remove_at(index)
		if _quit_requested:
			get_tree().quit()
			return


func _poll_peer(entry: Dictionary) -> bool:
	var peer: StreamPeerTCP = entry.peer
	if peer.poll() != OK or peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		return false
	var count := peer.get_available_bytes()
	if count <= 0:
		return true
	var packet := peer.get_partial_data(mini(count, 65536))
	if packet[0] != OK:
		return false
	var buffer: PackedByteArray = entry.buffer
	buffer.append_array(packet[1])
	var start := 0
	var newline := buffer.find(10, start)
	while newline != -1:
		if newline - start >= MAX_LINE:
			return false
		var reply := _dispatch(buffer.slice(start, newline).get_string_from_utf8())
		var payload := (JSON.stringify(reply) + "\n").to_utf8_buffer()
		if payload.size() > MAX_LINE:
			payload = (JSON.stringify(_reply(reply.id, null, "Result too large")) + "\n").to_utf8_buffer()
		if peer.put_data(payload) != OK:
			return false
		if _quit_requested:
			return true
		start = newline + 1
		newline = buffer.find(10, start)
	entry.buffer = buffer.slice(start)
	return entry.buffer.size() < MAX_LINE


func register_action(action: String, callback: Callable) -> void:
	_actions[action] = callback


func record_error(message: String, stack: String = "") -> void:
	if not is_processing():
		return
	if _errors.size() == MAX_ERRORS:
		_errors.pop_front()
	_errors.append({
		"ts": Time.get_unix_time_from_system(), "source": "client", "level": "ERROR",
		"message": message, "stack": stack, "raw_line": message,
	})


func _reply(id: Variant, result: Variant, error: Variant = null) -> Dictionary:
	return {"id": id, "ok": error == null, "result": result, "error": error}


func _dispatch(line: String) -> Dictionary:
	var json := JSON.new()
	if json.parse(line) != OK or not json.data is Dictionary:
		return _reply(null, null, "Invalid JSON request")
	var request: Dictionary = json.data
	var id: Variant = request.get("id")
	var method: Variant = request.get("method")
	var params: Variant = request.get("params", {})
	if not id is String:
		return _reply(null, null, "Invalid request ID")
	if not method is String or not params is Dictionary:
		return _reply(id, null, "Invalid request")
	var supplied_token: Variant = request.get("token")
	if _token.is_empty() or not supplied_token is String or supplied_token != _token:
		return _reply(id, null, "Invalid token")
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
			if max_depth is float or max_depth is int:
				_collect_controls(scene, clampi(int(max_depth), 0, 32), elements)
			return _reply(id, {"elements": elements})
		"invoke_action":
			return _reply(id, _invoke(scene, params))
		"drain_errors":
			var pending := _errors.duplicate()
			_errors.clear()
			return _reply(id, {"errors": pending})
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
			var max_width: Variant = params.get("max_width", 960)
			if not (max_width is int or max_width is float) or not is_finite(float(max_width)) or max_width < 1:
				return _reply(id, null, "Expected a positive max_width")
			if params.get("format", "png") != "png":
				return _reply(id, null, "Only PNG capture is supported")
			if DisplayServer.get_name() == "headless" or get_viewport() == null:
				return _reply(id, null, "Viewport capture unavailable")
			if get_viewport().get_texture() == null:
				return _reply(id, null, "Viewport texture unavailable")
			var image := get_viewport().get_texture().get_image()
			if image == null or image.is_empty():
				return _reply(id, null, "Viewport capture unavailable")
			var target_width := int(clamp(float(max_width), 1.0, 960.0))
			if image.get_width() > target_width:
				var target_height := maxi(1, int(round(float(image.get_height()) * target_width / image.get_width())))
				image.resize(target_width, target_height, Image.INTERPOLATE_BILINEAR)
			image.convert(Image.FORMAT_RGB8)
			var png := image.save_png_to_buffer()
			if png.is_empty():
				return _reply(id, null, "PNG encoding failed")
			return _reply(id, {
				"width": image.get_width(), "height": image.get_height(),
				"format": "png", "data_b64": Marshalls.raw_to_base64(png),
			})
		"set_time_scale":
			var scale: Variant = params.get("scale")
			if not (scale is int or scale is float) or not is_finite(float(scale)):
				return _reply(id, null, "Expected a finite scale")
			Engine.time_scale = clamp(float(scale), 0.1, 10.0)
			return _reply(id, {"ok": true, "scale": Engine.time_scale})
		"reload_or_relogin":
			var err := get_tree().reload_current_scene()
			return _reply(id, {
				"ok": err == OK,
				"detail": "Reloaded current scene" if err == OK else "Reload failed",
			})
		"shutdown":
			_quit_requested = true
			return _reply(id, {"ok": true})
	return _reply(id, null, "Unknown method")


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
