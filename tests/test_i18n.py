from __future__ import annotations

import unittest

from proteus import i18n
from proteus.i18n import LANGUAGES, get_language, set_language, tr, translate_widgets


class TranslationTests(unittest.TestCase):
    def tearDown(self) -> None:
        set_language("en")

    def test_languages_are_registered(self) -> None:
        self.assertEqual(set(LANGUAGES), {"en", "ru"})

    def test_english_is_the_default_and_falls_back(self) -> None:
        set_language("en")
        self.assertEqual(get_language(), "en")
        self.assertEqual(tr("Build complete"), "Build complete")
        self.assertEqual(tr("Not in the catalog"), "Not in the catalog")

    def test_unknown_language_falls_back_to_english(self) -> None:
        self.assertEqual(set_language("fr"), "en")
        self.assertEqual(get_language(), "en")

    def test_russian_catalog_and_placeholders(self) -> None:
        set_language("ru")
        self.assertEqual(tr("Build complete"), "Сборка завершена")
        self.assertEqual(
            tr("Build complete: {count} file(s).", count=3),
            "Сборка завершена: файлов — 3.",
        )
        # Unknown keys stay English instead of failing.
        self.assertEqual(tr("Not in the catalog"), "Not in the catalog")

    def test_malformed_template_does_not_raise(self) -> None:
        set_language("ru")
        # Supplying a value for a template without placeholders is harmless.
        self.assertEqual(tr("Build complete", count=1), "Сборка завершена")


class FakeWidget:
    """Minimal Tk widget stand-in for the tree walker."""

    def __init__(
        self,
        widget_class: str,
        *,
        text: str = "",
        textvariable: str = "",
        tabs: list[str] | None = None,
        columns: list[str] | None = None,
    ) -> None:
        self.widget_class = widget_class
        self.options = {"text": text, "textvariable": textvariable}
        if textvariable:
            # Tk stores a Tcl variable name here; a non-empty value means the
            # label follows a StringVar and must not be rewritten.
            self.options["textvariable"] = textvariable
        self.children: list[FakeWidget] = []
        self.tab_text = {tab: tab for tab in tabs or []}
        self.headings = {column: column for column in columns or []}

    def winfo_class(self) -> str:
        return self.widget_class

    def winfo_children(self) -> list["FakeWidget"]:
        return self.children

    def cget(self, name: str) -> str:
        return self.options.get(name, "")

    def configure(self, **values: str) -> None:
        self.options.update(values)

    def tabs(self) -> list[str]:
        return list(self.tab_text)

    def tab(self, tab: str, option: str | None = None, value: str | None = None, **kwargs: str):
        if "text" in kwargs:
            self.tab_text[tab] = kwargs["text"]
        if option is None:
            return self.tab_text[tab]
        if value is not None:
            self.tab_text[tab] = value
        return self.tab_text[tab]

    def __getitem__(self, name: str) -> list[str]:
        if name == "columns":
            return list(self.headings)
        raise KeyError(name)

    def heading(self, column: str, option: str | None = None, value: str | None = None, **kwargs: str):
        if "text" in kwargs:
            self.headings[column] = kwargs["text"]
        if option is None:
            return self.headings[column]
        if value is not None:
            self.headings[column] = value
        return self.headings[column]


class WidgetTranslationTests(unittest.TestCase):
    def tearDown(self) -> None:
        set_language("en")

    def _tree(self) -> FakeWidget:
        root = FakeWidget("TFrame")
        label = FakeWidget("TLabel", text="Build complete")
        dynamic = FakeWidget("TLabel", text="Idle", textvariable="status")
        child = FakeWidget("TLabel", text="Clear log")
        label.children.append(child)
        notebook = FakeWidget("TNotebook", tabs=["Preview", "History"])
        table = FakeWidget("Treeview", columns=["Original", "Generated"])
        root.children.extend([label, dynamic, notebook, table])
        return root

    def test_widgets_switch_to_russian_and_back(self) -> None:
        tree = self._tree()
        set_language("ru")
        translate_widgets(tree)

        label = tree.children[0]
        self.assertEqual(label.cget("text"), "Сборка завершена")
        self.assertEqual(label.children[0].cget("text"), "Очистить журнал")
        # Bound to a StringVar: must stay untouched.
        self.assertEqual(tree.children[1].cget("text"), "Idle")
        notebook = tree.children[2]
        self.assertEqual(notebook.tab("Preview"), "Предпросмотр")
        self.assertEqual(notebook.tab("History"), "История")
        table = tree.children[3]
        self.assertEqual(table.heading("Original"), "Оригинал")
        self.assertEqual(table.heading("Generated"), "Создано")

        set_language("en")
        translate_widgets(tree)
        self.assertEqual(label.cget("text"), "Build complete")
        self.assertEqual(label.children[0].cget("text"), "Clear log")
        self.assertEqual(notebook.tab("Preview"), "Preview")
        self.assertEqual(table.heading("Original"), "Original")

    def test_translates_nested_tabs(self) -> None:
        root = FakeWidget("TFrame")
        notebook = FakeWidget("TNotebook", tabs=["Settings", "Options"])
        root.children.append(notebook)
        set_language("ru")
        translate_widgets(root)
        self.assertEqual(notebook.tab("Settings"), "Настройки")
        self.assertEqual(notebook.tab("Options"), "Параметры")


if __name__ == "__main__":
    unittest.main()
