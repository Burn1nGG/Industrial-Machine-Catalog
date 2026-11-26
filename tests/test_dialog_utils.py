import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QMessageBox

from ui.dialog_utils import ask_yes_cancel


class DialogUtilsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_yes_and_cancel_buttons_return_expected_result(self):
        def click_button(index):
            def exec_dialog(dialog):
                self.assertEqual([button.text() for button in dialog.buttons()], ["Да", "Отмена"])
                dialog.buttons()[index].click()
                return 0
            return exec_dialog

        with patch.object(QMessageBox, "exec", click_button(0)):
            self.assertTrue(ask_yes_cancel(None, "Подтверждение", "Продолжить?"))

        with patch.object(QMessageBox, "exec", click_button(1)):
            self.assertFalse(ask_yes_cancel(None, "Подтверждение", "Продолжить?"))


if __name__ == "__main__":
    unittest.main()
