from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk


SUPPORTED_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".bmp",
    ".webp",
    ".tif",
    ".tiff",
}

_engine = None


def get_engine():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR

        _engine = RapidOCR()
    return _engine


def _box_center(box):
    xs = [float(point[0]) for point in box]
    ys = [float(point[1]) for point in box]
    return sum(xs) / len(xs), sum(ys) / len(ys), max(ys) - min(ys)


def arrange_text(result) -> str:
    """Reorder OCR fragments into readable lines while preserving paragraph gaps."""
    items = []
    for entry in result or []:
        box, text, _score = entry
        text = str(text).strip()
        if not text:
            continue
        center_x, center_y, height = _box_center(box)
        items.append((center_y, center_x, height, text))

    if not items:
        return ""

    items.sort(key=lambda item: (item[0], item[1]))
    heights = sorted(item[2] for item in items)
    median_height = heights[len(heights) // 2] or 10.0
    line_tolerance = max(6.0, median_height * 0.55)

    line_groups = []
    current_group = []
    current_y = None

    for item in items:
        center_y = item[0]
        if not current_group:
            current_group = [item]
            current_y = center_y
            continue

        if abs(center_y - current_y) <= line_tolerance:
            current_group.append(item)
            current_y = sum(entry[0] for entry in current_group) / len(current_group)
        else:
            line_groups.append(current_group)
            current_group = [item]
            current_y = center_y

    if current_group:
        line_groups.append(current_group)

    lines = []
    previous_y = None
    for group in line_groups:
        group_y = sum(entry[0] for entry in group) / len(group)
        if (
            previous_y is not None
            and group_y - previous_y > median_height * 1.9
            and lines
            and lines[-1] != ""
        ):
            lines.append("")
        lines.append(" ".join(entry[3] for entry in sorted(group, key=lambda item: item[1])))
        previous_y = group_y

    return "\n".join(lines).strip()


def recognize_image(path: Path) -> str:
    result, _elapsed = get_engine()(str(path))
    return arrange_text(result)


def is_supported(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS


class OcrWindow:
    def __init__(self, root: tk.Tk, initial_paths: list[Path]):
        self.root = root
        self.files: list[Path] = []
        self.busy = False

        self.root.title("图片转文字（离线）")
        self.root.geometry("900x680")
        self.root.minsize(760, 540)
        self.root.option_add("*Font", ("Microsoft YaHei UI", 10))

        toolbar = ttk.Frame(root, padding=(14, 12, 14, 6))
        toolbar.pack(fill="x")

        self.choose_button = ttk.Button(toolbar, text="选择图片", command=self.choose_files)
        self.choose_button.pack(side="left")

        self.retry_button = ttk.Button(toolbar, text="重新识别", command=self.run_ocr)
        self.retry_button.pack(side="left", padx=(8, 0))

        self.copy_button = ttk.Button(toolbar, text="复制全部", command=self.copy_text)
        self.copy_button.pack(side="left", padx=(8, 0))

        self.save_button = ttk.Button(toolbar, text="保存为文本", command=self.save_text)
        self.save_button.pack(side="left", padx=(8, 0))

        self.auto_copy = tk.BooleanVar(value=True)
        ttk.Checkbutton(toolbar, text="识别后自动复制", variable=self.auto_copy).pack(
            side="right"
        )

        hint = ttk.Label(
            root,
            text=(
                "支持截图、文档、表格和带文字的图片。结果只在本机处理，不会上传。"
                "纯风景或人物照片只能识别其中的文字。"
            ),
            foreground="#555555",
            padding=(14, 0, 14, 8),
        )
        hint.pack(fill="x")

        text_frame = ttk.Frame(root, padding=(14, 0, 14, 8))
        text_frame.pack(fill="both", expand=True)

        self.text = tk.Text(
            text_frame,
            wrap="word",
            undo=True,
            padx=12,
            pady=10,
            borderwidth=1,
            relief="solid",
            font=("Microsoft YaHei UI", 11),
        )
        scrollbar = ttk.Scrollbar(text_frame, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=scrollbar.set)
        self.text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        status_frame = ttk.Frame(root, padding=(14, 0, 14, 12))
        status_frame.pack(fill="x")
        self.status = ttk.Label(status_frame, text="请选择一张图片。", foreground="#444444")
        self.status.pack(side="left")

        if initial_paths:
            self.load_files(initial_paths)
        else:
            self.root.after(250, self.choose_files)

    def set_busy(self, busy: bool):
        self.busy = busy
        state = "disabled" if busy else "normal"
        for button in (
            self.choose_button,
            self.retry_button,
            self.copy_button,
            self.save_button,
        ):
            button.configure(state=state)
        if busy:
            self.root.configure(cursor="watch")
        else:
            self.root.configure(cursor="")

    def choose_files(self):
        if self.busy:
            return
        selected = filedialog.askopenfilenames(
            title="选择要识别的图片",
            filetypes=[
                ("图片", "*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff"),
                ("所有文件", "*.*"),
            ],
        )
        if selected:
            self.load_files([Path(path) for path in selected])

    def load_files(self, paths: list[Path]):
        valid = [path for path in paths if is_supported(path)]
        invalid = [path for path in paths if not is_supported(path)]

        if invalid:
            messagebox.showwarning(
                "文件格式",
                "以下文件不是支持的图片格式：\n" + "\n".join(path.name for path in invalid),
            )
        if not valid:
            self.status.configure(text="没有可识别的图片。")
            return

        self.files = valid
        self.run_ocr()

    def run_ocr(self):
        if self.busy or not self.files:
            return

        self.set_busy(True)
        self.status.configure(text="正在识别，请稍候……")
        files = list(self.files)
        threading.Thread(target=self._worker, args=(files,), daemon=True).start()

    def _worker(self, files: list[Path]):
        try:
            results = []
            errors = []
            for path in files:
                try:
                    text = recognize_image(path)
                    results.append((path, text))
                except Exception as exc:  # Keep processing the remaining files.
                    errors.append((path, str(exc)))
            self.root.after(0, lambda: self._finish(results, errors))
        except Exception as exc:
            message = str(exc)
            self.root.after(0, lambda: self._fail(message))

    def _finish(self, results, errors):
        self.set_busy(False)
        parts = []
        empty_files = []

        for path, text in results:
            if text.strip():
                parts.append(f"【{path.name}】\n{text}" if len(results) > 1 else text)
            else:
                empty_files.append(path.name)

        output = "\n\n".join(parts)
        self.text.delete("1.0", "end")
        self.text.insert("1.0", output)

        if output and self.auto_copy.get():
            self._copy_to_clipboard(output)

        status_parts = []
        if output:
            status_parts.append(f"已识别 {len(parts)} 张图片，文字已复制到剪贴板。")
        if empty_files:
            status_parts.append("未找到文字：" + "、".join(empty_files))
        if errors:
            status_parts.append("识别失败：" + "、".join(path.name for path, _ in errors))
        self.status.configure(text=" ".join(status_parts) or "没有识别到文字。")

    def _fail(self, message: str):
        self.set_busy(False)
        self.status.configure(text="识别失败。")
        messagebox.showerror("识别失败", message)

    def _copy_to_clipboard(self, text: str):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update_idletasks()

    def copy_text(self):
        text = self.text.get("1.0", "end-1c")
        if not text.strip():
            messagebox.showinfo("没有文字", "当前没有可复制的识别结果。")
            return
        self._copy_to_clipboard(text)
        self.status.configure(text="已复制到剪贴板。")

    def save_text(self):
        text = self.text.get("1.0", "end-1c")
        if not text.strip():
            messagebox.showinfo("没有文字", "当前没有可保存的识别结果。")
            return
        initial_name = (self.files[0].stem if self.files else "识别结果") + ".ocr.txt"
        target = filedialog.asksaveasfilename(
            title="保存识别结果",
            defaultextension=".txt",
            initialfile=initial_name,
            filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")],
        )
        if not target:
            return
        Path(target).write_text(text, encoding="utf-8-sig")
        self.status.configure(text=f"已保存到 {target}")


def run_headless(paths: list[Path]) -> int:
    exit_code = 0
    for path in paths:
        if not is_supported(path):
            print(f"跳过不支持的图片：{path}", file=sys.stderr)
            exit_code = 2
            continue
        try:
            text = recognize_image(path)
        except Exception as exc:
            print(f"识别失败：{path.name}: {exc}", file=sys.stderr)
            exit_code = 1
            continue
        print(f"【{path.name}】")
        print(text if text else "（未识别到文字）")
        print()
    return exit_code


def main() -> int:
    parser = argparse.ArgumentParser(description="Offline image-to-text using RapidOCR.")
    parser.add_argument("images", nargs="*", help="Image files to recognize.")
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Print recognized text to stdout instead of opening the window.",
    )
    args = parser.parse_args()
    paths = [Path(path) for path in args.images]

    if args.headless:
        return run_headless(paths)

    root = tk.Tk()
    OcrWindow(root, paths)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
