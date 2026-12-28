"""「如何設定服務帳戶」: one step at a time, each with its own link, in one
small window that floats above the browser (使用者 2026-12-28).

The settings window and LAB stop being on top meanwhile: they are blocked while
this window is open, so they could be neither moved nor minimised and covered
the page the user had to follow. What a step needs (key file, address, link) is
filled in here and goes straight into the boxes of the settings window; nothing
is saved before 「完成並儲存」, which is that window's own 「儲存」.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from .sheets import spreadsheet_gid_from_url
from .ui_theme import DIALOG_THEME
from .window_chrome import ThemedDialog

ACCOUNTS = "https://console.cloud.google.com/iam-admin/serviceaccounts"
KEY_STEP, SHARE_STEP, URL_STEP = 4, 5, 6      # counted from 0

# title, text of the link button, link, what to do, how to tell it worked
STEPS = (
    ("建立專案", "打開「新增專案」", "https://console.cloud.google.com/projectcreate",
     ("用<b>要使用這個 LAB 的人自己的 Gmail</b> 登入。第一次會請你同意條款；要你開「兩步驟驗證」就照做，開好再按上面的連結。",
      "「專案名稱」打英文，至少 4 個字，例如 <b>LAB sheet</b>，其他不用動。",
      "按「<b>建立</b>」，等幾秒。"),
     "右上角鈴鐺出現「建立專案」和綠色勾勾。已經有專案的話，直接按下一步。"),
    ("開啟試算表功能", "打開 Google Sheets API", "https://console.cloud.google.com/apis/library/sheets.googleapis.com",
     ("看最上面「Google Cloud」右邊的<b>專案名稱</b>，要是剛剛那個；不是就點它換過去。",
      "按藍色的「<b>啟用</b>」，等幾秒。",
      "如果要你綁信用卡，不用綁，這個功能免費。"),
     "「啟用」變成「管理」，或看到「API 已啟用」。"),
    ("建立服務帳戶", "打開「服務帳戶」", ACCOUNTS,
     ("叫你選專案時，選<b>同一個</b>專案。",
      "按上面的「<b>＋ 建立服務帳戶</b>」。",
      "名稱打 <b>lab-sheet</b>，按「<b>建立並繼續</b>」。",
      "後面問角色、權限都不用選，直接按「<b>完成</b>」。"),
     "清單多一行很長的 email，結尾是 gserviceaccount.com。"),
    ("下載金鑰檔", "打開「服務帳戶」", ACCOUNTS,
     ("點剛剛建立的那個<b>很長的 email</b>。",
      "上面選「<b>金鑰</b>」→「<b>新增金鑰</b>」→「<b>建立新的金鑰</b>」。",
      "選 <b>JSON</b>，按「<b>建立</b>」，檔案會自動下載。"),
     "「下載」資料夾多一個 .json 檔。它等於密碼，不要傳給別人，也不要刪掉。"),
    ("把金鑰檔放進來", "", "", (), ""),
    ("把試算表分享給它", "打開我的試算表", "https://docs.google.com/spreadsheets/",
     ("按「<b>複製</b>」，複製下面這個 email。",
      "打開 LAB 要用的那份試算表，按右上角「<b>共用</b>」。還沒有的話，跟給你 LAB 的人要一份，按「檔案 → 建立副本」。",
      "貼上 email，權限選「<b>編輯者</b>」，按「<b>傳送</b>」或「共用」。"),
     "「共用」的名單裡看得到這個 email，後面寫「編輯者」。"),
    ("貼上試算表網址", "", "",
     ("在試算表下方，點到 LAB 要用的<b>那個分頁</b>。",
      "複製瀏覽器最上面的<b>整串網址</b>，貼到下面。",
      "按「<b>完成並儲存</b>」，LAB 會自己讀一次試算表。"),
     ""),
)

STYLE = DIALOG_THEME + """
QDialog QLabel#guideTitle { color: #f1eff5; font-size: 16px; font-weight: 600; }
QDialog QLabel#guideText { color: #d8d5df; font-size: 13px; }
QDialog QLabel#guideMuted { color: #9c97a6; font-size: 12px; }
QDialog QLabel#guideDone { color: #b9b4c4; font-size: 12px; }
QDialog QPushButton#guideStep { min-height: 22px; min-width: 22px; max-width: 22px; padding: 0;
    border-radius: 12px; color: #9c97a6; background: transparent; }
QDialog QPushButton#guideStep[now="true"] { color: #f0e8fa; background: #302b3a; border-color: #8068ed; }
QDialog QLineEdit { min-height: 26px; padding: 2px 8px; }
QDialog QFrame#guideDrop { background: #111116; border: 1px dashed #62568e; border-radius: 8px; }
QDialog QFrame#guideDrop[over="true"] { background: #1d1a28; border-color: #9486f5; }
"""


def dropped_file(mime) -> str:
    """The one file being dropped, else ''."""
    files = [url.toLocalFile() for url in mime.urls() if url.isLocalFile()] if mime.hasUrls() else []
    return files[0] if len(files) == 1 and Path(files[0]).is_file() else ""


def dropped_link(mime) -> str:
    """The link of a sheet being dropped (from the browser), else ''."""
    text = mime.text().strip() if mime.hasText() else ""
    return text if "docs.google.com/spreadsheets" in text else ""


def same_tab(one: str, other: str) -> bool:
    """Two links of the same tab of the same sheet (?usp=…, #gid=… or not)."""
    def tab(link):
        found = re.search(r"/spreadsheets/d/([\w-]{3,})", link)
        return (found.group(1), spreadsheet_gid_from_url(link)) if found else None
    return tab(one) is not None and tab(one) == tab(other)


def newest_key(folder: str) -> Path | None:
    """The service account key downloaded last (step 4 just saved it there).
    Only its kind is looked at; nothing of it is kept or shown."""
    try:
        files = [(path.stat().st_mtime, path) for path in Path(folder).glob("*.json")
                 if path.stat().st_size < 20_000]
    except OSError:
        return None
    for _when, path in sorted(files, reverse=True)[:20]:
        try:
            content = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (isinstance(content, dict) and content.get("type") == "service_account"
                and content.get("client_email") and content.get("private_key")):
            return path
    return None


def ago(when: float, now: float | None = None) -> str:
    minutes = max(0, int(((time.time() if now is None else now) - when) // 60))
    return ("剛剛" if minutes < 1 else f"{minutes} 分鐘前" if minutes < 60
            else f"{minutes // 60} 小時前" if minutes < 1440 else f"{minutes // 1440} 天前")


def keep_on_top(window: QWidget, on: bool) -> None:
    """Only the place of the window: changing Qt's flag would hide it, and a
    window that waits for its answer (exec) ends when it is hidden."""
    if QApplication.platformName() != "windows":
        return
    from .windows import HWND_NOTOPMOST, HWND_TOPMOST, SWP_KEEP_PLACE, user32
    user32.SetWindowPos(int(window.winId()), HWND_TOPMOST if on else HWND_NOTOPMOST,
                        0, 0, 0, 0, SWP_KEEP_PLACE)


class SheetSetupGuide(ThemedDialog):
    def __init__(self, settings, email_of):
        # No owner: clicking a window brings its owner up with it, and the
        # settings window would cover the browser again.
        super().__init__(None)
        self.settings, self.email_of = settings, email_of
        self.link_before = settings.sheet_fields["spreadsheet_url"].text().strip()
        self.setProperty("desktopOnly", True)
        self.setWindowTitle("設定試算表")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 10, 18, 14)
        layout.setSpacing(10)
        numbers = QHBoxLayout()
        numbers.setSpacing(6)
        self.step_buttons = []
        for index, step in enumerate(STEPS):
            button = QPushButton(str(index + 1))
            button.setObjectName("guideStep")
            button.setToolTip(step[0])
            button.setAccessibleName(f"第 {index + 1} 步：{step[0]}")
            button.setAutoDefault(False)
            button.clicked.connect(lambda _=False, at=index: self.go(at))
            numbers.addWidget(button)
            self.step_buttons.append(button)
        numbers.addStretch(1)
        layout.addLayout(numbers)
        self.pages = QStackedWidget()
        for index in range(len(STEPS)):
            self.pages.addWidget(self._page(index))
        layout.addWidget(self.pages, 1)
        row = QHBoxLayout()
        self.back = QPushButton("上一步")
        self.back.clicked.connect(lambda: self.go(self.pages.currentIndex() - 1))
        self.next = QPushButton()
        self.next.setProperty("messageRole", "accept")
        self.next.setDefault(True)
        self.next.clicked.connect(self._next)
        row.addWidget(self.back)
        row.addStretch(1)
        row.addWidget(self.next)
        layout.addLayout(row)
        self.setStyleSheet(STYLE)
        self.install_chrome(show_minimize=True)
        self.resize(430, 400)
        for text_box in (self.email, self.url):
            text_box.setAcceptDrops(False)          # the window takes the file
        self.setAcceptDrops(True)
        self._look = QTimer(self)       # the download of step 4 shows up by itself
        self._look.setInterval(2000)
        self._look.timeout.connect(self._show_key)
        for name in ("service_account_file", "spreadsheet_url"):
            settings.sheet_fields[name].textChanged.connect(self._refresh)
        # A computer that has its key only needs the sheet of this 方案.
        self.go(SHARE_STEP if self._email() else KEY_STEP if self._path() else 0)

    # ---- the pages ---------------------------------------------------------
    def _label(self, name: str, text: str = "") -> QLabel:
        label = QLabel(text)
        label.setObjectName(name)
        label.setWordWrap(True)
        return label

    def _page(self, index: int) -> QWidget:
        title, link_text, link, todo, done = STEPS[index]
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 2, 0, 0)
        box.setSpacing(10)
        box.addWidget(self._label("guideTitle", f"第 {index + 1} 步：{title}"))
        if link:
            line = QHBoxLayout()
            button = QPushButton(link_text)
            button.setProperty("messageRole", "accept")
            button.setAutoDefault(False)
            button.clicked.connect(lambda _=False, url=link: QDesktopServices.openUrl(QUrl(url)))
            line.addWidget(button)
            copy = QPushButton("複製連結")
            copy.setAutoDefault(False)
            copy.clicked.connect(lambda _=False, url=link: self._copy(copy, url, "複製連結"))
            line.addWidget(copy)
            line.addStretch(1)
            box.addLayout(line)
            shown = self._label("guideMuted", link.removeprefix("https://"))
            shown.setTextInteractionFlags(Qt.TextSelectableByMouse)
            box.addWidget(shown)
        for number, text in enumerate(todo, 1):
            line = QHBoxLayout()
            line.setSpacing(8)
            mark = QLabel(f"{number}、")
            mark.setObjectName("guideText")
            mark.setFixedWidth(20)
            line.addWidget(mark, 0, Qt.AlignTop)
            words = self._label("guideText", text)
            words.setAlignment(Qt.AlignTop | Qt.AlignLeft)
            line.addWidget(words, 1)
            box.addLayout(line)
        if index == KEY_STEP:
            self._key_page(box)
        elif index == SHARE_STEP:
            line = QHBoxLayout()
            self.email = QLineEdit()
            self.email.setReadOnly(True)
            line.addWidget(self.email, 1)
            self.copy_email = QPushButton("複製")
            self.copy_email.setAutoDefault(False)
            self.copy_email.clicked.connect(lambda: self._copy(self.copy_email, self._email(), "複製"))
            line.addWidget(self.copy_email)
            box.addLayout(line)
        elif index == URL_STEP:
            self.url = QLineEdit(self.settings.sheet_fields["spreadsheet_url"].text())
            self.url.setPlaceholderText("在這裡貼上網址")
            self.url.setClearButtonEnabled(True)
            self.url.textChanged.connect(self.settings.sheet_fields["spreadsheet_url"].setText)
            box.addWidget(self.url)
            self.url_note = self._label("guideMuted")
            box.addWidget(self.url_note)
        if done:
            box.addWidget(self._label("guideDone", f"成功的樣子：{done}"))
        box.addStretch(1)
        return page

    def _key_page(self, box) -> None:
        self.drop = QFrame()
        self.drop.setObjectName("guideDrop")
        inside = QVBoxLayout(self.drop)
        inside.setContentsMargins(14, 18, 14, 18)
        inside.setSpacing(8)
        text = self._label("guideText", "把剛剛下載的 <b>.json</b> 檔拖到這裡")
        text.setAlignment(Qt.AlignCenter)
        inside.addWidget(text)
        self.pick = QPushButton("選擇檔案")
        self.pick.setAutoDefault(False)
        self.pick.clicked.connect(lambda: self.settings._browse_service_account_file(self))
        inside.addWidget(self.pick, 0, Qt.AlignCenter)
        box.addWidget(self.drop)
        self.found = QPushButton()
        self.found.setProperty("messageRole", "accept")
        self.found.setAutoDefault(False)
        self.found.clicked.connect(lambda: self.take(self.found.property("file")))
        self.found_label = self._label("guideMuted")
        box.addWidget(self.found_label)
        box.addWidget(self.found)
        self.key_note = self._label("guideDone")
        box.addWidget(self.key_note)

    # ---- what is filled in -------------------------------------------------
    def _path(self) -> str:
        return self.settings.sheet_fields["service_account_file"].text().strip()

    def _email(self) -> str:
        return self.email_of(self._path()) if self._path() else ""

    def _copy(self, button: QPushButton, text: str, again: str) -> None:
        QApplication.clipboard().setText(text)
        button.setText("已複製")
        QTimer.singleShot(1500, button, lambda: button.setText(again))

    def take(self, path: str) -> bool:
        """A key file dropped or found. One that is none changes nothing."""
        if not path or not self.email_of(path):
            self.key_note.setText("這個檔案不是服務帳戶的金鑰，沒有放進去。請回第 4 步下載 JSON。")
            return False
        self.settings.sheet_fields["service_account_file"].setText(str(Path(path)))
        self._refresh()         # also when it is the one already used: a refusal before it goes away
        return True

    def _show_key(self) -> None:
        folder = QStandardPaths.writableLocation(QStandardPaths.DownloadLocation)
        found = newest_key(folder)
        used = self._path()
        show = found is not None and (not used or Path(used) != found)
        self.found.setVisible(show)
        self.found_label.setVisible(show)
        if show:
            self.found.setProperty("file", str(found))
            self.found.setText("用這個檔案")
            self.found_label.setText(f"在「下載」資料夾找到：{found.name}（{ago(found.stat().st_mtime)}）")

    def _refresh(self) -> None:
        email, url = self._email(), self.settings.sheet_fields["spreadsheet_url"].text().strip()
        self.key_note.setText(f"已放進來：{Path(self._path()).name}，可以按下一步。" if email else
                              f"原本的金鑰檔「{Path(self._path()).name}」讀不到了。請重新放進來，或回第 4 步再下載一個。"
                              if self._path() else "")
        self.email.setText(email or "還沒有金鑰檔，請先做第 5 步")
        self.email.setCursorPosition(0)
        self.email.setToolTip(email)
        self.copy_email.setEnabled(bool(email))
        if self.url.text() != self.settings.sheet_fields["spreadsheet_url"].text():
            self.url.setText(self.settings.sheet_fields["spreadsheet_url"].text())
        right_link = bool(re.search(r"docs\.google\.com/spreadsheets/d/(?!e/)[\w-]+", url)
                          and "/pubhtml" not in url and spreadsheet_gid_from_url(url))
        self.url_note.setText("還沒有金鑰檔，請先做第 5 步。" if not email else
                              "網址結尾會有 gid=數字。" if not url else self.settings.gid_preview.text())
        # What keeps 「完成並儲存」 grey is said as clearly as the steps.
        self.url_note.setObjectName("guideMuted" if email and (right_link or not url) else "guideText")
        self.url_note.style().unpolish(self.url_note)
        self.url_note.style().polish(self.url_note)
        at = self.pages.currentIndex()
        if at == KEY_STEP:
            self._show_key()
        for index, button in enumerate(self.step_buttons):
            button.setProperty("now", index == at)
            button.style().unpolish(button)
            button.style().polish(button)
        self.back.setVisible(at > 0)
        self.next.setText("完成並儲存" if at == URL_STEP else "下一步")
        self.next.setEnabled(bool(email) if at == KEY_STEP else True if at != URL_STEP else
                             bool(email) and right_link)

    def go(self, index: int) -> None:
        self.pages.setCurrentIndex(max(0, min(index, len(STEPS) - 1)))
        self._refresh()
        if self.pages.currentIndex() == KEY_STEP:
            self._look.start()
        else:
            self._look.stop()

    def _next(self) -> None:
        if self.pages.currentIndex() == URL_STEP:
            link = self.settings.sheet_fields["spreadsheet_url"]
            if same_tab(link.text(), self.link_before):
                link.setText(self.link_before)      # another spelling is no new sheet to 「儲存」
            self.accept()
        else:
            self.go(self.pages.currentIndex() + 1)

    # ---- a file dropped anywhere on this window ----------------------------
    def _over(self, on: bool) -> None:
        self.drop.setProperty("over", on)
        self.drop.style().unpolish(self.drop)
        self.drop.style().polish(self.drop)

    def dragEnterEvent(self, event) -> None:
        if dropped_file(event.mimeData()):
            event.acceptProposedAction()
            self.go(KEY_STEP)
            self._over(True)
        elif dropped_link(event.mimeData()):
            event.acceptProposedAction()
            self.go(URL_STEP)

    def dragLeaveEvent(self, event) -> None:
        self._over(False)

    def dropEvent(self, event) -> None:
        self._over(False)
        event.acceptProposedAction()
        if dropped_link(event.mimeData()):
            self.url.setText(dropped_link(event.mimeData()))
        else:
            self.take(dropped_file(event.mimeData()))

    # ---- its place ---------------------------------------------------------
    def run(self) -> bool:
        """Shown until it is closed. True: 「完成並儲存」 was pressed."""
        area = (self.settings.screen() or QApplication.primaryScreen()).availableGeometry()
        self.move(area.right() - self.width() - 60, area.bottom() - self.height() - 24)
        main = self.settings.parentWidget()
        below = [window for window in (self.settings, main)
                 if window is not None and window.windowFlags() & Qt.WindowStaysOnTopHint]
        for window in below:
            keep_on_top(window, False)
        try:
            finished = self.exec() == ThemedDialog.Accepted
            if not finished and not self.url.text().strip():
                self.url.setText(self.link_before)      # emptied and closed: not a wish to remove it
            return finished
        finally:
            self._look.stop()
            for window in reversed(below):
                keep_on_top(window, True)
            self.settings.raise_()
            self.settings.activateWindow()
