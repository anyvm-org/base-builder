import ast
import os
import unittest

BUILD_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "build.py")


def _main_func():
    with open(BUILD_PY) as fh:
        tree = ast.parse(fh.read(), BUILD_PY)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "main":
            return node
    raise AssertionError("build.py has no main()")


def _is_postbuild_hook_test(expr):
    """True for the condition `run_hook("postBuild")`."""
    return (isinstance(expr, ast.Call)
            and isinstance(expr.func, ast.Name) and expr.func.id == "run_hook"
            and len(expr.args) == 1
            and isinstance(expr.args[0], ast.Constant)
            and expr.args[0].value == "postBuild")


def _wait_ssh_calls(node):
    return [n for n in ast.walk(node)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
            and n.func.id == "_wait_ssh"]


class PostBuildSshRetryTests(unittest.TestCase):
    """The ssh wait after the post-build reboot must get the same one-reboot
    retry as the pre-hook wait: netbsd x86 sometimes boots there with no DHCP
    lease, and without restart_cb that one bad boot failed the whole job."""

    def test_postbuild_wait_passes_restart_cb(self):
        blocks = [n for n in ast.walk(_main_func())
                  if isinstance(n, ast.If) and _is_postbuild_hook_test(n.test)]
        self.assertEqual(len(blocks), 1, "expected one `if run_hook(\"postBuild\")`")
        calls = _wait_ssh_calls(blocks[0])
        self.assertEqual(len(calls), 1, "expected one _wait_ssh() after postBuild")
        kw = {k.arg: k.value for k in calls[0].keywords}
        self.assertIn("restart_cb", kw)
        self.assertIsInstance(kw["restart_cb"], ast.Name)
        self.assertEqual(kw["restart_cb"].id, "_restart")

    def test_every_wait_ssh_in_main_can_restart(self):
        # main() has no wait that should fail on the first bad boot.
        for call in _wait_ssh_calls(_main_func()):
            names = [k.arg for k in call.keywords]
            self.assertIn("restart_cb", names,
                          "_wait_ssh() at build.py:%d has no restart_cb" % call.lineno)


if __name__ == "__main__":
    unittest.main()
