extends Control

@onready var _title_label: Label = $TitleLabel
@onready var _bag_button: Button = $BagButton
@onready var _buggy_button: Button = $BuggyButton


func _ready() -> void:
	_bag_button.set_meta("openplaytest_id", "btn_bag")
	_buggy_button.set_meta("openplaytest_id", "btn_buggy")
	_bag_button.pressed.connect(_open_bag)
	_buggy_button.pressed.connect(_trigger_fault)

	var adapter := get_node_or_null("/root/OpenPlaytestAdapter")
	if adapter != null:
		adapter.register_action("reset_scene", _reset_scene_action)
		adapter.register_action("open_bag", _open_bag_action)


func _open_bag() -> void:
	_title_label.text = "Bag opened"


func _trigger_fault() -> void:
	var adapter := get_node_or_null("/root/OpenPlaytestAdapter")
	if adapter != null:
		adapter.record_error("GodotSampleError: simulated journal null ref")


func _open_bag_action(_params: Dictionary) -> Dictionary:
	_open_bag()
	return {"ok": true, "detail": "Opened bag"}


func _reset_scene_action(_params: Dictionary) -> Dictionary:
	var err := get_tree().reload_current_scene()
	return {"ok": err == OK, "detail": "Reloaded current scene" if err == OK else "Reload failed"}
