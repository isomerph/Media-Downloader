import sys, unittest
sys.path.insert(0, "src")


class LazyImportRepair(unittest.TestCase):
    def test_executors_are_callable(self):
        import shiboken6  # noqa: F401
        from core.pyenv import repair_lazy_imports
        repair_lazy_imports()
        import concurrent.futures as c
        self.assertTrue(callable(c.ThreadPoolExecutor))
        with c.ThreadPoolExecutor(2) as ex:
            self.assertEqual(ex.submit(lambda: 7).result(), 7)


if __name__ == "__main__":
    unittest.main()
