"""Check the pinned godot-cpp loader before starting any native builds."""

import json
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]

# Review these when upgrading godot-cpp. Seven require deprecated=yes on 4.8.
DEPRECATED = {
    "mem_alloc", "mem_realloc", "mem_free", "object_cast_to",
    "classdb_construct_object2", "classdb_get_class_tag", "classdb_register_extension_class5",
    "string_new_with_utf8_chars_and_len", "string_new_with_utf16_chars_and_len",
}

# Known omissions in ace561a. Remove with the matching binding update.
NOT_RESET = {
    "print_error", "object_get_script_instance", "object_set_script_instance",
    "editor_register_get_classes_used_callback", "register_main_loop_callbacks",
}


class GDExtensionTest(unittest.TestCase):
    def test_pinned_loader(self):
        source = (ROOT / "godot-cpp/src/godot.cpp").read_text()
        interface = json.loads((ROOT / "godot/core/extension/gdextension_interface.json").read_text())
        functions = {entry["name"]: entry for entry in interface["interface"]}

        # print_error is resolved directly so the loader can report subsequent failures.
        loaded = set(re.findall(r"^\s*LOAD_PROC_ADDRESS\((\w+),", source, re.M))
        loaded.update(re.findall(r'\bp_get_proc_address\("(\w+)"\)', source))
        reset = set(re.findall(r"^\s*RESET_PROC_ADDRESS\((\w+)\);", source, re.M))
        declared = set(re.findall(r"^\w+\s+gdextension_interface_(\w+)\s*=", source, re.M))
        self.assertEqual(declared, loaded | {"get_proc_address"})
        self.assertEqual(loaded - functions.keys(), set())
        self.assertEqual({name for name in loaded if "deprecated" in functions[name]}, DEPRECATED)
        self.assertEqual(reset - loaded, set())
        self.assertEqual(loaded - reset, NOT_RESET)
