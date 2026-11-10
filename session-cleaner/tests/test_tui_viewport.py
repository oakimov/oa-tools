"""Unit tests for shared TUI list viewport helpers."""

from tui_kit import clamp_list_offset, list_page_size, move_list_cursor, terminal_rows


def test_clamp_list_offset_keeps_cursor_visible():
    assert clamp_list_offset(cursor=0, offset=5, page_size=10, n_items=50) == 0
    assert clamp_list_offset(cursor=15, offset=0, page_size=10, n_items=50) == 6
    assert clamp_list_offset(cursor=9, offset=0, page_size=10, n_items=50) == 0
    assert clamp_list_offset(cursor=49, offset=0, page_size=10, n_items=50) == 40


def test_clamp_list_offset_empty_and_short_lists():
    assert clamp_list_offset(cursor=0, offset=3, page_size=10, n_items=0) == 0
    assert clamp_list_offset(cursor=2, offset=0, page_size=10, n_items=5) == 0
    assert clamp_list_offset(cursor=4, offset=0, page_size=10, n_items=5) == 0


def test_move_list_cursor_clamps():
    assert move_list_cursor(5, -1, 10) == 4
    assert move_list_cursor(0, -1, 10) == 0
    assert move_list_cursor(9, 1, 10) == 9
    assert move_list_cursor(0, 25, 10) == 9
    assert move_list_cursor(3, -25, 10) == 0
    assert move_list_cursor(0, 1, 0) == 0


def test_list_page_size_positive():
    # Outside a running prompt_toolkit app this uses shutil/default, but must
    # never return < 1 even with huge chrome.
    assert list_page_size(content_chrome=10_000) == 1
    assert list_page_size(content_chrome=0) >= 1
    assert terminal_rows() >= 1


def test_browser_list_drill_page_keys_move_by_page():
    from browser_tui import ListDrillTUI, VIEW_TOP, VIEW_MID

    class Stub(ListDrillTUI):
        APP_TITLE = "Test"
        TOP_NOUN = "project"
        TOP_NOUN_PLURAL = "projects"
        MID_NOUN_PLURAL = "sessions"

        def _scan_top(self):
            return self._tops

        def _top_label(self, top):
            return top["name"]

        def _top_children(self, top):
            return top["items"]

        def _top_size(self, top):
            return 0

        def _mid_row_text(self, item):
            return f"{item}\n"

        def _mid_name(self, item):
            return item

        def _get_messages(self, item):
            return []

        def _confirm_detail_one(self, item):
            return item

        def _confirm_detail_many(self, items):
            return ",".join(items)

        def _delete_mid_one(self, item):
            return "ok"

        def _delete_mid_many(self, items):
            return "ok"

        def _top_page_size(self):
            return 5

        def _mid_page_size(self):
            return 5

    tui = Stub()
    tui._tops = [{"name": f"p{i}", "items": [f"s{j}" for j in range(20)]} for i in range(30)]
    tui.top_items = tui._tops
    tui.view = VIEW_TOP

    tui._move_top_cursor(1)
    assert tui.top_cursor == 1
    assert tui.top_offset == 0

    tui._move_top_cursor(5)
    assert tui.top_cursor == 6
    assert tui.top_offset == 2  # cursor 6 visible in window of 5 starting at 2

    tui._move_top_cursor(-5)
    assert tui.top_cursor == 1
    assert tui.top_offset == 1

    # Mid list
    tui.current_top = tui.top_items[0]
    tui.view = VIEW_MID
    tui.mid_cursor = 0
    tui.mid_offset = 0
    tui._move_mid_cursor(5)
    assert tui.mid_cursor == 5
    assert tui.mid_offset == 1

    rendered = tui._render_mid()
    texts = "".join(t for _, t in rendered)
    assert "s5" in texts
    assert "s0" not in texts  # scrolled off the top
    assert "[2-6/20]" in texts


def test_cursor_agent_views_windowed():
    from cursor_tui import CursorCleanerTUI, VIEW_AGENTS, VIEW_AGENT_MEMBERS

    class FakeAgent:
        def __init__(self, i):
            self.name = f"agent-{i}"
            self.workspace_path = f"/tmp/ws{i}"
            self.member_ids = [f"m{j}" for j in range(3)]
            self.composer_member_ids = []
            self.attributed_size = 100
            self.is_archived = False
            self.project_id = f"p{i}"

    tui = CursorCleanerTUI()
    tui._agent_page_size = lambda: 5  # type: ignore
    tui._amem_page_size = lambda: 5  # type: ignore
    tui._display_folder = lambda p: p  # type: ignore
    tui.agent_projects = [FakeAgent(i) for i in range(20)]
    tui.view = VIEW_AGENTS

    tui._move_agent_cursor(7)
    assert tui.agent_cursor == 7
    assert tui.agent_offset == 3
    text = "".join(t for _, t in tui._render_agents())
    assert "agent-7" in text
    assert "agent-0" not in text
    assert "[4-8/20]" in text

    tui.current_agent = tui.agent_projects[0]
    tui.agent_members = [
        {"member_id": f"mem-{i}", "is_composer": False, "bubble_count": 0}
        for i in range(20)
    ]
    tui.view = VIEW_AGENT_MEMBERS
    tui.amem_cursor = 0
    tui.amem_offset = 0
    tui._move_amem_cursor(9)
    assert tui.amem_cursor == 9
    assert tui.amem_offset == 5
    text = "".join(t for _, t in tui._render_agent_members())
    assert "mem-9" in text
    assert "mem-0" not in text


def _load_converter_module():
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "transcript-converter.py"
    spec = importlib.util.spec_from_file_location("transcript_converter_mod", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_converter_list_windowed():
    mod = _load_converter_module()
    ConverterTUI = mod.ConverterTUI
    V_TOP = mod.V_TOP
    V_MID = mod.V_MID
    V_DROPDOWN = mod.V_DROPDOWN

    class Src:
        def top_label(self, p):
            return p["name"]

        def top_children(self, p):
            return p["items"]

        def top_size(self, p):
            return 0

        def mid_row_text(self, s):
            return f"{s}\n"

        def is_exportable(self, s):
            return True

    tui = object.__new__(ConverterTUI)
    tui.APP_TITLE = "Session Converter"
    tui._source_name = "OpenCode"
    tui._source = Src()
    tui._projects = [{"name": f"p{i}", "items": [f"s{j}" for j in range(20)]} for i in range(30)]
    tui._top_cursor = 0
    tui._top_offset = 0
    tui._sel_top = set()
    tui._top_page_size = lambda: 5
    tui._mid_page_size = lambda: 5
    tui._dropdown_page_size = lambda: 5
    tui._view = V_TOP

    tui._move_top_cursor(6)
    assert tui._top_cursor == 6
    assert tui._top_offset == 2
    text = "".join(t for _, t in tui._render_top())
    assert "p6" in text
    assert "p0" not in text

    tui._current_project = tui._projects[0]
    tui._mid_cursor = 0
    tui._mid_offset = 0
    tui._sel_mid = set()
    tui._visible_children = lambda: tui._current_project["items"]  # type: ignore
    tui._view = V_MID
    tui._move_mid_cursor(5)
    text = "".join(t for _, t in tui._render_mid())
    assert "s5" in text
    assert "s0" not in text

    tui._dropdown_tools = [f"tool-{i}" for i in range(20)]
    tui._dropdown_available = {n: True for n in tui._dropdown_tools}
    tui._dropdown_cursor = 0
    tui._dropdown_offset = 0
    tui._dropdown_type = 0
    tui._view = V_DROPDOWN
    tui._move_dropdown_cursor(8)
    text = "".join(t for _, t in tui._render_dropdown())
    assert "tool-8" in text
    assert "tool-0" not in text


def test_all_cleaner_tui_classes_importable():
    """Every cleaner entry-point TUI must import cleanly after the viewport work."""
    from cleaner import TOOLS
    import importlib

    assert set(TOOLS) == {"claude", "cursor", "codex", "opencode", "pi", "omp", "devin"}
    for key, path in TOOLS.items():
        mod_name, cls_name = path.rsplit(".", 1)
        mod = importlib.import_module(mod_name)
        cls = getattr(mod, cls_name)
        assert callable(cls), key
    # Embedded secondary browsers + converter
    from cursor_tui import CursorCliChatsTUI
    from devin_tui import AcpsCleanerTUI
    mod = _load_converter_module()
    assert issubclass(CursorCliChatsTUI, object)
    assert issubclass(AcpsCleanerTUI, object)
    assert issubclass(mod.ConverterTUI, object)