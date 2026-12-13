"""The commands in src/*.py are thin wrappers; make sure each one at least compiles
and imports its main(). (Catches a broken entry point before it reaches the Pi.)"""

import ast
import importlib
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))


class EntryPointTests(unittest.TestCase):
    def test_each_entry_point_imports_a_main(self):
        scripts = sorted(SRC.glob("*.py"))
        self.assertGreaterEqual(len(scripts), 5)
        for script in scripts:
            with self.subTest(script=script.name):
                tree = ast.parse(script.read_text(), filename=str(script))
                imports = [n for n in tree.body if isinstance(n, ast.ImportFrom)
                           and any(a.name == "main" for a in n.names)]
                self.assertEqual(len(imports), 1, "expected 'from <module> import main'")
                module = importlib.import_module(imports[0].module)
                self.assertTrue(callable(getattr(module, "main", None)))


if __name__ == "__main__":
    unittest.main()
