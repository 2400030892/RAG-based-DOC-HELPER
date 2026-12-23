"""A small desktop window for choosing documents and asking questions."""

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

from app import ask_document, format_sources
from documents import PDFPasswordRequired, load_document
from retrieval import SearchIndex


class DocumentWindow:
    def __init__(self, root, model):
        self.root = root
        self.model = model
        self.index = None
        self.history = []
        self.last_passages = []
        self.events = queue.Queue()
        self.busy = False

        root.title("Document Q&A Assistant")
        root.geometry("860x650")
        root.minsize(560, 440)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)

        frame = ttk.Frame(root, padding=24)
        frame.grid(sticky="nsew")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(4, weight=1)

        ttk.Label(frame, text="Document Q&A", font=("TkDefaultFont", 24, "bold")).grid(
            row=0, column=0, sticky="w", pady=(0, 18)
        )
        self.file_label = ttk.Label(frame, text="Choose a PDF or Word document", wraplength=560)
        self.file_label.grid(row=1, column=0, sticky="w", padx=(0, 12))
        self.open_button = ttk.Button(frame, text="Upload document", command=self.choose_file)
        self.open_button.grid(row=1, column=1, sticky="e")

        self.status = tk.StringVar(value="Ready · PDF, DOCX and DOC")
        ttk.Label(frame, textvariable=self.status, wraplength=720).grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(8, 16)
        )
        ttk.Label(frame, text="Questions and answers", font=("TkDefaultFont", 13, "bold")).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(0, 8)
        )
        self.transcript = ScrolledText(frame, wrap="word", padx=14, pady=12, height=12)
        self.transcript.grid(row=4, column=0, columnspan=2, sticky="nsew")
        self.transcript.tag_configure("heading", font=("TkDefaultFont", 13, "bold"))
        self.transcript.configure(state="disabled")

        self.sources_button = ttk.Button(
            frame, text="View source passages", command=self.show_passages, state="disabled"
        )
        self.sources_button.grid(row=5, column=0, sticky="w", pady=(8, 10))

        self.question = ttk.Entry(frame, state="disabled", font=("TkDefaultFont", 14))
        self.question.grid(row=6, column=0, sticky="ew", padx=(0, 8), pady=(5, 0), ipady=5)
        self.question.bind("<Return>", self.submit_question)
        self.ask_button = ttk.Button(frame, text="Ask", command=self.submit_question, state="disabled")
        self.ask_button.grid(row=6, column=1, sticky="e", pady=(5, 0))
        self.append_text("Upload a document to start. Your questions and document text stay on your computer.\n")

    def append_text(self, text, tag=None, clear=False):
        self.transcript.configure(state="normal")
        if clear:
            self.transcript.delete("1.0", "end")
        self.transcript.insert("end", text, tag or ())
        self.transcript.see("end")
        self.transcript.configure(state="disabled")

    def set_busy(self, busy):
        self.busy = busy
        self.open_button.configure(state="disabled" if busy else "normal")
        state = "normal" if not busy and self.index is not None else "disabled"
        self.question.configure(state=state)
        self.ask_button.configure(state=state)
        self.sources_button.configure(
            state="normal" if not busy and self.last_passages else "disabled"
        )

    def start_task(self, task, completed, failed=None):
        self.set_busy(True)

        def worker():
            try:
                result = task(lambda message: self.events.put(("progress", message)))
                self.events.put(("result", result))
            except Exception as error:
                self.events.put(("error", error))

        def poll():
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                self.root.after(80, poll)
                return

            if kind == "progress":
                self.status.set(value)
                self.root.after(0, poll)
                return

            self.set_busy(False)
            if kind == "result":
                completed(value)
            elif failed:
                failed(value)
            else:
                self.status.set(f"Error: {value}")

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(80, poll)

    def choose_file(self):
        path = filedialog.askopenfilename(
            title="Choose a PDF or Word document",
            filetypes=[("PDF and Word", ("*.pdf", "*.docx", "*.doc")), ("All files", "*")],
        )
        if path:
            self.load(path)

    def load(self, path, password=None):
        self.status.set(f"Preparing {Path(path).name}...")

        def task(progress):
            chunks, notices = load_document(path, password, progress)
            return SearchIndex(chunks, progress), notices

        def completed(result):
            self.index, notices = result
            self.history.clear()
            self.last_passages = []
            self.file_label.configure(text=Path(path).name)
            self.root.title(f"{Path(path).name} — Document Q&A ({self.model})")
            self.status.set(f"Ready · {len(self.index.chunks)} searchable passages")
            self.append_text(f"Loaded {Path(path).name}. Ask a question about this document.\n\n", clear=True)
            for notice in [*notices, self.index.warning]:
                if notice:
                    self.append_text(f"Note: {notice}\n")
            self.set_busy(False)
            self.question.focus_set()

        def failed(error):
            if isinstance(error, PDFPasswordRequired):
                password = simpledialog.askstring("PDF password", str(error), show="*", parent=self.root)
                if password:
                    self.load(path, password)
                    return
            self.status.set(f"Unable to load {Path(path).name}: {error}")

        self.start_task(task, completed, failed)

    def submit_question(self, event=None):
        if self.busy or self.index is None:
            return
        question = self.question.get().strip()
        if not question:
            return
        self.question.delete(0, "end")
        self.append_text(f"\nYou: {question}\n", "heading")
        self.status.set("Searching the document and generating an answer...")

        def completed(result):
            answer, self.last_passages = result
            self.history.append((question, answer))
            self.append_text(f"\nAssistant: {answer}\n")
            if self.last_passages:
                self.append_text(f"References reviewed: {format_sources(self.last_passages)}\n")
            self.status.set("Ready for another question")
            self.set_busy(False)
            self.question.focus_set()

        self.start_task(
            lambda progress: ask_document(question, self.index, self.model, history=self.history),
            completed,
        )

    def show_passages(self):
        window = tk.Toplevel(self.root)
        window.title("Retrieved source passages")
        window.geometry("720x500")
        text = ScrolledText(window, wrap="word", padx=14, pady=12)
        text.pack(fill="both", expand=True)
        for passage in self.last_passages:
            text.insert("end", f"[{passage['source']}]\n{passage['text']}\n\n")
        text.configure(state="disabled")


def open_window(model, path=None):
    root = tk.Tk()
    window = DocumentWindow(root, model)
    if path:
        root.after(100, lambda: window.load(path))
    root.mainloop()
