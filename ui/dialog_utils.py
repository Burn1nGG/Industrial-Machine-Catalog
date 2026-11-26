from PySide6.QtWidgets import QMessageBox


def ask_yes_cancel(parent, title, text) -> bool:
    dialog = QMessageBox(QMessageBox.Icon.Question, title, text, parent=parent)
    yes_button = dialog.addButton("Да", QMessageBox.ButtonRole.YesRole)
    cancel_button = dialog.addButton("Отмена", QMessageBox.ButtonRole.NoRole)
    dialog.setDefaultButton(cancel_button)
    dialog.setEscapeButton(cancel_button)
    dialog.exec()
    return dialog.clickedButton() == yes_button
