"""Theme BO TRÒN tích hợp cho ttk: tự sinh ảnh nine-patch (xem rounded.py) rồi gán cho nút, ô nhập, combobox, tab,
thanh cuộn, ô chọn, nút radio và thẻ - theo đúng cách theme Forest/Azure làm, nhưng không cần file ảnh/.tcl nào.

Độ an toàn: mỗi nhóm widget được áp dụng riêng, kiểm tra bằng cách tạo thử widget, và HOÀN TÁC nếu lỗi (nhóm đó giữ kiểu phẳng
của clam). Lý do được ghi vào báo cáo chẩn đoán (Trợ giúp > Chẩn đoán giao diện).
"""
from __future__ import annotations

from typing import Callable

from zalo_analyzer.app import rounded

_IMAGES: dict[str, dict] = {}        # giữ tham chiếu PhotoImage (nếu bị thu gom, ảnh sẽ biến mất)


def theme_name(dark: bool) -> str:
    return "zalo-dark" if dark else "zalo-light"


def apply(root, style, dark: bool) -> list[str]:
    """Tạo (lần đầu) và áp dụng theme bo tròn. Trả về các dòng báo cáo (chỉ có nội dung ở lần tạo đầu)."""
    from zalo_analyzer.app.theme import _BUILTIN, configure_colors   # import muộn: tránh vòng phụ thuộc
    name = theme_name(dark)
    if name in style.theme_names():
        style.theme_use(name)
        return []

    import tkinter as tk
    c = _BUILTIN[dark]
    style.theme_create(name, parent="clam")
    style.theme_use(name)
    configure_colors(style, c)
    images = {k: tk.PhotoImage(master=root, data=rounded.png_base64(v), format="png")
              for k, v in rounded.build_image_set(c).items()}
    _IMAGES[name] = images
    report = [f"Theme bo tròn {name}: đã sinh {len(images)} ảnh"]

    groups: list[tuple[str, list[str], Callable[[], None], Callable[[], object]]] = [
        ("nút", ["TButton", "Accent.TButton"], lambda: _buttons(style, images, c), lambda: _probe(root, "Button")),
        ("ô nhập", [], lambda: _entries(style, images, c), lambda: _probe(root, "Entry")),
        ("combobox", ["TCombobox"], lambda: _combobox(style, images, c), lambda: _probe(root, "Combobox")),
        ("tab", ["TNotebook.Tab"], lambda: _tabs(style, images, c), lambda: _probe(root, "Notebook")),
        ("thanh cuộn", ["Vertical.TScrollbar", "Horizontal.TScrollbar"], lambda: _scrollbars(style, images),
         lambda: _probe(root, "Scrollbar")),
        ("ô chọn", [], lambda: _checks(style, images, c), lambda: _probe(root, "Checkbutton")),
        ("nút radio", [], lambda: _radios(style, images, c), lambda: _probe(root, "Radiobutton")),
        ("thẻ", ["Card.TFrame"], lambda: _cards(style, images), lambda: _probe(root, "Frame", style="Card.TFrame")),
    ]
    for label, layouts, build, probe in groups:
        saved = {n: _safe_layout(style, n) for n in layouts}
        try:
            build()
            probe()
        except Exception as exc:  # noqa: BLE001 - TclError và mọi lỗi định dạng: hoàn tác nhóm này
            for n, lay in saved.items():
                try:
                    if lay:
                        style.layout(n, lay)
                except Exception:  # noqa: BLE001
                    pass
            report.append(f"  {label}: LỖI - {exc} (giữ kiểu phẳng cho nhóm này)")
        else:
            report.append(f"  {label}: ok")
    return report


def _safe_layout(style, name: str):
    try:
        return style.layout(name)
    except Exception:  # noqa: BLE001
        return None


def _probe(root, kind: str, style: str | None = None) -> None:
    """Tạo thử một widget rồi hủy: phát hiện layout/element hỏng ngay lúc áp dụng thay vì khi người dùng mở cửa sổ."""
    from tkinter import ttk
    w = getattr(ttk, kind)(root, **({"style": style} if style else {}))
    try:
        root.update_idletasks()
    finally:
        w.destroy()


def _s(img) -> str:
    return str(img)


# ---------------------------------------------------------------------------------------- các nhóm widget
def _buttons(style, im, c) -> None:
    for prefix, name in (("btn", "RBtn"), ("acc", "RAcc")):
        style.element_create(f"{name}.button", "image", _s(im[prefix]),
                             ("disabled", _s(im[f"{prefix}_dis"])), ("pressed", _s(im[f"{prefix}_press"])),
                             ("active", _s(im[f"{prefix}_hover"])), border=10, sticky="nsew")
    layout = lambda el: [(el, {"sticky": "nsew", "children": [("Button.padding", {"sticky": "nsew", "children": [  # noqa: E731
        ("Button.label", {"side": "left", "expand": True})]})]})]
    style.layout("TButton", layout("RBtn.button"))
    style.layout("Accent.TButton", layout("RAcc.button"))
    style.configure("TButton", padding=(16, 7), anchor="center", foreground=c["fg"])
    style.configure("Accent.TButton", padding=(18, 7), anchor="center", foreground="#ffffff")
    style.map("TButton", foreground=[("disabled", c["muted"])])
    style.map("Accent.TButton", foreground=[("disabled", c["muted"])])


def _entries(style, im, c) -> None:
    style.element_create("Entry.field", "image", _s(im["field"]),
                         ("disabled", _s(im["field_dis"])), ("focus", _s(im["field_focus"])),
                         ("hover", _s(im["field_hover"])), border=9, padding=8, sticky="nsew")
    style.configure("TEntry", padding=(4, 4), fieldbackground=c["surface"], foreground=c["fg"])


def _combobox(style, im, c) -> None:
    style.element_create("Combobox.field", "image", _s(im["field"]),
                         ("disabled", _s(im["field_dis"])), ("focus", _s(im["field_focus"])),
                         ("hover", _s(im["field_hover"])), border=9, padding=8, sticky="nsew")
    style.element_create("RCombo.arrow", "image", _s(im["chev"]), ("disabled", _s(im["chev_dis"])),
                         width=24, sticky="e")
    style.layout("TCombobox", [("Combobox.field", {"sticky": "nswe", "children": [
        ("RCombo.arrow", {"side": "right", "sticky": "ns"}),
        ("Combobox.padding", {"expand": True, "sticky": "nswe", "children": [
            ("Combobox.textarea", {"sticky": "nswe"})]})]})])
    style.configure("TCombobox", padding=(4, 4), fieldbackground=c["surface"], foreground=c["fg"])


def _tabs(style, im, c) -> None:
    style.element_create("Notebook.tab", "image", _s(im["tab"]), ("selected", _s(im["tab_sel"])),
                         ("active", _s(im["tab_hover"])), border=10, padding=(16, 6))
    style.layout("TNotebook.Tab", [("Notebook.tab", {"children": [
        ("Notebook.padding", {"side": "top", "children": [("Notebook.label", {"side": "top", "sticky": ""})]})]})])
    style.configure("TNotebook", tabmargins=(4, 8, 4, 0))


def _scrollbars(style, im) -> None:
    for orient, o, sticky in (("Vertical", "v", "ns"), ("Horizontal", "h", "ew")):
        style.element_create(f"{orient}.Scrollbar.trough", "image", _s(im[f"{o}_trough"]), sticky=sticky)
        style.element_create(f"{orient}.Scrollbar.thumb", "image", _s(im[f"{o}_thumb"]),
                             ("pressed", _s(im[f"{o}_thumb_hover"])), ("active", _s(im[f"{o}_thumb_hover"])),
                             border=6, sticky=sticky)
        style.layout(f"{orient}.TScrollbar", [(f"{orient}.Scrollbar.trough", {"sticky": sticky, "children": [
            (f"{orient}.Scrollbar.thumb", {"expand": True})]})])


def _checks(style, im, c) -> None:
    style.element_create("Checkbutton.indicator", "image", _s(im["chk"]),
                         ("selected", "disabled", _s(im["chk_on_dis"])), ("disabled", _s(im["chk_dis"])),
                         ("pressed", "selected", _s(im["chk_on"])), ("active", "selected", _s(im["chk_on_hover"])),
                         ("selected", _s(im["chk_on"])), ("active", _s(im["chk_hover"])), width=26, sticky="w")
    style.configure("TCheckbutton", padding=4)


def _radios(style, im, c) -> None:
    style.element_create("Radiobutton.indicator", "image", _s(im["rad"]),
                         ("selected", "disabled", _s(im["rad_on_dis"])), ("disabled", _s(im["rad_dis"])),
                         ("pressed", "selected", _s(im["rad_on"])), ("active", "selected", _s(im["rad_on"])),
                         ("selected", _s(im["rad_on"])), ("active", _s(im["rad_hover"])), width=26, sticky="w")
    style.configure("TRadiobutton", padding=4)


def _cards(style, im) -> None:
    style.element_create("Card.field", "image", _s(im["card"]), border=13, padding=4, sticky="nsew")
    style.layout("Card.TFrame", [("Card.field", {"children": [("Card.padding", {"expand": 1})]})])
