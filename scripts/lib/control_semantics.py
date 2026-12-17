"""Shared control categories for reuse review: native markup and component names map to the same set.

Names are matched by suffix so prefixed kits (`ElButton`, `VanStepper`, `MuiSelect`) work without a package list.
Order matters: the first matching category wins, so `DatePicker` is a date control rather than a select.
"""
from __future__ import annotations

import re
from typing import List, Optional, Set, Tuple

COMPONENT_PATTERNS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("date", ("DatePicker", "TimePicker", "DateTimePicker", "RangePicker", "CalendarPicker", "Calendar")),
    ("file", ("Upload", "Uploader")),
    ("number", ("InputNumber", "NumberInput", "NumberField", "Stepper")),
    ("textarea", ("TextArea", "Textarea")),
    ("text", ("Input", "TextField", "SearchBar")),
    ("select", ("Select", "Picker", "Cascader", "Combobox", "AutoComplete", "Autocomplete")),
    ("checkbox", ("Checkbox", "CheckboxGroup", "CheckList")),
    ("radio", ("Radio", "RadioGroup")),
    ("switch", ("Switch", "Toggle")),
    ("range", ("Slider",)),
    ("tabs", ("Tabs", "Segmented", "SegmentedControl")),
    ("choice", ("Selector", "CheckableTag", "ToggleButtonGroup", "ChipGroup")),
    ("dialog", ("Modal", "Dialog", "Drawer", "Popup", "ActionSheet", "BottomSheet")),
    ("action", ("Button", "Btn", "ButtonBase")),
)

# Component categories worth suggesting for each native category.
RELATED = {
    "action": ("action",), "text": ("text",), "textarea": ("textarea",), "number": ("number",),
    "select": ("select",), "checkbox": ("checkbox", "switch"), "radio": ("radio", "choice"),
    "switch": ("switch",), "range": ("range",), "date": ("date",), "file": ("file",),
    "tabs": ("tabs",), "choice": ("choice", "tabs", "radio", "checkbox"), "dialog": ("dialog",),
}

_INPUT_TYPES = {
    "": "text", "text": "text", "email": "text", "password": "text", "search": "text", "tel": "text",
    "url": "text", "number": "number", "checkbox": "checkbox", "radio": "radio", "range": "range",
    "date": "date", "time": "date", "datetime-local": "date", "month": "date", "week": "date",
    "file": "file", "button": "action", "submit": "action", "reset": "action",
}
NATIVE_TAGS = {"button", "input", "textarea", "select", "dialog"}

# Comments and strings are consumed so examples do not count. Generic calls like useRef<Input>() are skipped.
IMPORT_PATTERN = r"""import\s+(?:type\s+)?(?:\{([^}]{1,800})\}|([A-Z][A-Za-z0-9_]*))\s+from\s+['"]([^'"]+)['"]"""
SOURCE_RE = re.compile(
    r"""<!--.*?-->|/\*.*?\*/|(?<!:)//[^\n]*|"""
    r"""(?<!\w)'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"|`(?:\\.|[^`\\])*`|"""
    + IMPORT_PATTERN + r"""|<(?P<tag>[\w-]+)(?=[\s/>.])(?!>\s*\()""", re.S)


def component_category(name: str) -> Optional[str]:
    """Category of an exported or local component name, or None for layout and display components."""
    for category, patterns in COMPONENT_PATTERNS:
        if any(name == p or name.endswith(p) for p in patterns):
            return category
    return None


def tag_attributes(source: str, start: int) -> str:
    """Attribute text after a tag name, skipping quotes and `{...}` so `=>` does not end the tag."""
    depth, quote, i = 0, "", start
    while i < len(source):
        ch = source[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "\"'`":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        elif ch == ">" and depth == 0:
            return source[start:i]
        i += 1
    return source[start:]


def _attr(attrs: str, name: str) -> Optional[str]:
    match = re.search(r"""(?:^|\s)%s\s*=\s*(?:"([^"]*)"|'([^']*)'|\{\s*['"]([^'"]*)['"]\s*\}|([\w-]+))""" % name,
                      attrs, re.I)
    return next((g for g in match.groups() if g is not None), "").strip().lower() if match else None


def native_category(tag: str, attrs: str) -> Optional[str]:
    """Category of a native form or dialog element. Other elements are not reviewed."""
    role = _attr(attrs, "role")
    if tag == "input":
        # A missing or dynamic `type={expr}` is reviewed as a text field.
        category = _INPUT_TYPES.get(_attr(attrs, "type") or "")
        return "switch" if category == "checkbox" and role == "switch" else category
    if tag == "button":
        if role == "tab":
            return "tabs"
        if role == "switch":
            return "switch"
        if role in ("radio", "option", "checkbox") or re.search(r"aria-(?:pressed|checked|selected)\s*=", attrs):
            return "choice"
        # Selected styling driven by a comparison usually means a single-choice group.
        if re.search(r"""(?:className|:class)\s*=\s*["{][^}"]*?(?:===|!==|==)""", attrs):
            return "choice"
        return "action"
    return {"textarea": "textarea", "select": "select", "dialog": "dialog"}.get(tag)


def scan(source: str) -> Tuple[List[Tuple[Optional[str], Optional[str], str]], List[Tuple[str, int, int]]]:
    """Return value imports `(named, default, spec)` and tags `(name, start, end)`, ignoring comments and strings."""
    imports, tags = [], []
    for token in SOURCE_RE.finditer(source):
        tag = token["tag"]
        if tag:
            tags.append((tag, token.start(), token.end()))
            continue
        named, default, spec = token.group(1), token.group(2), token.group(3)
        if spec and not re.match(r"import\s+type\b", token[0]):
            imports.append((named, default, spec))
    return imports, tags


def imported_names(named: Optional[str], default: Optional[str]) -> List[Tuple[str, str]]:
    """`(original, local)` pairs for value imports, skipping inline `type` specifiers."""
    pairs = []
    for item in (default or named or "").split(","):
        parts = item.split()
        if parts and parts[0] != "type":
            pairs.append((parts[0], parts[-1]))
    return pairs


def kebab(name: str) -> str:
    """Convert a CamelCase component name to its kebab-case tag form."""
    return re.sub(r"(?<!^)([A-Z])", r"-\1", name).lower()


def file_control_usage(source: str, vue: bool) -> Tuple[Set[str], Set[str]]:
    """Control categories one file renders natively and through components.

    Components count when imported and rendered, or as globally registered kebab tags in Vue (`<el-button>`).
    """
    imports, found = scan(source)
    tags = {tag for tag, _, _ in found}
    native: Set[str] = set()
    for tag, _, end in found:
        if tag in NATIVE_TAGS:
            category = native_category(tag, tag_attributes(source, end))
            if category:
                native.add(category)
    components: Set[str] = set()
    for named, default, _ in imports:
        for original, local in imported_names(named, default):
            if local in tags or (vue and kebab(local) in tags):
                category = component_category(original)
                if category:
                    components.add(category)
    if vue:
        for tag in tags:
            if "-" in tag:
                category = component_category("".join(part.title() for part in tag.split("-")))
                if category:
                    components.add(category)
    return native, components
