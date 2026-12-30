"""Read-only, stage-specific calibration for OPEN DEMO positions.

One native position (not simply a row count) is required. These are provisional
rectangles for human review, never an instruction to click or submit.
"""
from __future__ import annotations
import re
from .calibration_scan import ScanReport, Candidate, inspect_all_targets

POSITION_GRID_KEYS = (
    "positions_entry_price", "position_order_lot", "position_order_row",
)
POSITION_EDIT_KEYS = ("position_sl_input","position_tp_input","position_modify_confirm")

def _first_ctrader_row(grid,header):
    """Where the first position will stand in an empty cTrader list: right
    below the column names. Measured on a real one: names 28 px high, rows 32."""
    from types import SimpleNamespace
    height=round((header.bottom-header.top)*32/28)
    if height<10 or header.bottom+height>grid.bottom:
        raise ValueError("持倉清單太矮，看不到第一筆的位置：把下面那塊往上拉高一點，再尋找一次")
    return SimpleNamespace(left=grid.left,right=grid.right,top=header.bottom,bottom=header.bottom+height)


def mt5_row_rect(handle: int, row: int = 0):
    """Where the SL cell of that line of MT5's position list is on the screen
    now (read only, some 5 ms); None when that line is not all in sight."""
    from pywinauto import Desktop
    views=[v for v in Desktop(backend="win32").window(handle=handle).descendants()
           if v.class_name()=="SysListView32" and v.control_id()==10328 and v.is_visible()]
    if len(views)!=1 or not 0<=row<views[0].item_count():
        return None
    view=views[0]
    # LVM_GETTOPINDEX, LVM_GETCOUNTPERPAGE: a line scrolled away lies under the
    # column names, a click there opens nothing.
    first,shown=view.send_message(0x1027),view.send_message(0x1028)
    if not first<=row<first+shown:
        return None
    place={int(c["subitem"]):i for i,c in enumerate(view.columns())}.get(7)
    if place is None:
        return None
    area,cell=view.rectangle(),view.get_item(row,place).rectangle()
    rect=(area.left+max(0,cell.left),area.top+max(0,cell.top),
          min(area.right,area.left+cell.right),min(area.bottom,area.top+cell.bottom))
    return rect if rect[2]-rect[0]>=10 and rect[3]-rect[1]>=10 else None


def scan_position_grid(handle: int, platform: str, targets):
    from pywinauto import Desktop
    out=ScanReport(platform,tuple(targets))
    try:
        if platform=="cTrader":
            root=Desktop(backend="uia").window(handle=handle)
            grids=[
                x for x in root.descendants(control_type="DataGrid")
                if str(x.element_info.automation_id)=="PositionListDataGrid_AId"
                and x.is_visible()
            ]
            if not grids:
                raise ValueError("cTrader 最下面要切到 Positions 頁面，看得到持倉清單，再尋找一次")
            if len(grids)!=1:
                raise ValueError(
                    f"cTrader 畫面上有 {len(grids)} 張持倉清單；只留一張，再尋找一次"
                )
            grid=grids[0]
            # An empty list can keep a hidden row without any size.
            rows=[row for row in grid.descendants(control_type="DataItem")
                  if row.rectangle().bottom>row.rectangle().top]
            if len(rows)>1:
                raise ValueError(f"最多一筆持倉才認得出來，現在看到 {len(rows)} 筆；"
                                 "等剩一筆或沒有持倉時再尋找一次")
            headers={}
            for h in grid.descendants(control_type="HeaderItem"):
                name=str(h.window_text() or "").strip().casefold()
                # cTrader positions grid includes two unnamed action
                # columns; neither is a field and both can share "".
                if not name:
                    continue
                if name in headers:
                    raise ValueError(f"重複欄位 {name}")
                headers[name]=h.rectangle()
            columns={
                "positions_entry_price": ("entry price",),
                "position_order_lot": ("quantity",),
                "position_order_row": ("tp",),
            }
            english=any(name in headers for names in columns.values() for name in names)
            if rows:
                row=rows[0].rectangle()
            elif not headers:
                raise ValueError("持倉清單的欄名要看得到：把下面那塊往上拉高一點，再尋找一次；"
                                 "還是一樣就等有一筆持倉時再尋找")
            else:
                row=_first_ctrader_row(grid.rectangle(),next(iter(headers.values())))
            for key,label in targets:
                if key == "position_close_button":
                    out.reasons[key] = (
                        "平倉圖示沒有可靠的唯一 UIA 識別；請用手動校準框選"
                        "持倉列右側的實際平倉控制，不要選到 SL／TP 清除圖示。"
                    )
                    continue
                names=columns.get(key,())
                matches=[headers[n] for n in names if n in headers]
                if len(matches)!=1:
                    out.reasons[key]=(f"找不到唯一的欄位標題 {names}" if english else
                        "cTrader 要用英文介面：左下角 Settings → Application → General，"
                        "Language 選 English，再尋找一次")
                    continue
                h=matches[0]
                rect=(max(row.left,h.left),row.top,min(row.right,h.right),row.bottom)
                if rect[2]-rect[0]<10 or rect[3]-rect[1]<10:
                    out.reasons[key]="持倉列與欄位沒有有效交集"
                    continue
                out.candidates[key]=Candidate(key,rect,
                    "唯一 cTrader 持倉與欄位標題交集；僅候選，未自動雙擊／填入" if rows else
                    "現在沒有持倉：這是第一筆持倉會出現的位置")
            out.scanned=len(headers)+len(rows)+len(grids)
        else:
            root=Desktop(backend="win32").window(handle=handle)
            views=[
                v for v in root.descendants()
                if v.class_name()=="SysListView32" and v.control_id()==10328
                and v.is_visible()
            ]
            if len(views)!=1:
                raise ValueError("MT5 最下面要停在「交易」分頁，看得到持倉清單（沒有那一塊就按 Ctrl+T），再尋找一次")
            view=views[0]
            shown=view.columns()
            # Which column on the screen holds entry 6, volume 5, SL 7 (their
            # numbers in MT5 itself): a hidden column moves all behind it.
            try:place={int(c["subitem"]):i for i,c in enumerate(shown)}
            except Exception:
                if len(shown)<9:raise ValueError(_MT5_COLUMNS)
                place={6:5,5:4,7:6}
            rows=[]
            unreadable=0
            # No position: only the line with the balance is there. The first
            # position takes that very place (all rows are equally high).
            empty=view.item_count()==1 and not str(view.get_item(0,1).text() or "").strip()
            for i in range(0 if empty else view.item_count()):
                cells=[str(view.get_item(i,j).text() or "").strip() for j in range(9)]
                if not any(cells):
                    unreadable+=1
                    continue
                if rows and not cells[1]:
                    continue            # the line with the balance, readable here
                if not cells[1].isdigit() or len(cells[1])<5:
                    raise ValueError("MT5 最下面要停在「交易」分頁，最多一筆持倉、不能有掛單，再尋找一次")
                rows.append(i)
            ownerdraw_preview=False
            if not rows and unreadable==2 and view.item_count()==2:
                # Owner-drawn MT5 can return two blank subitems despite a
                # visible single trade and the account balance summary.
                # The first rectangle is only an UNVERIFIED preview target;
                # NEVER treat this as an actual counted/confirmed position.
                rows=[0]
                ownerdraw_preview=True
            if empty:
                rows=[0]
            if len(rows)!=1:
                raise ValueError(
                    "MT5 的「交易」清單最多一筆持倉才認得出來，也不能有掛單；"
                    "請在沒有持倉或只有一筆時再尋找一次"
                )
            origin=view.rectangle()
            # Visual MT5 columns: symbol 0, order 1, time 2, type 3,
            # volume 4, entry 5, SL 6, TP 7.
            columns={"positions_entry_price":place.get(6),"position_order_lot":place.get(5),
                     "position_order_row":place.get(7)}
            for key,label in targets:
                if key == "position_close_button":
                    out.reasons[key] = (
                        "MT5 平倉控制尚未有可靠的原生辨識；請用手動校準"
                        "框選你確認的平倉控制，不要選 SL／TP 欄位旁的清除叉號。"
                    )
                    continue
                if key not in columns:continue
                if columns[key] is None:
                    out.reasons[key]=_MT5_COLUMNS
                    continue
                raw=view.get_item(rows[0],columns[key]).rectangle()
                rect=(origin.left+raw.left,origin.top+raw.top,
                      origin.left+raw.right,origin.top+raw.bottom)
                if rect[2]-rect[0]<10 or rect[3]-rect[1]<10:
                    out.reasons[key]="持倉欄位沒有可預覽的矩形"
                    continue
                out.candidates[key]=Candidate(
                    key,rect,
                    ("低信度：MT5 原生清單文字無法讀回，僅按 1+摘要列結構"
                     "推測第一個可見列；可能不是持倉，必須人工黃框核對；"
                     "不可用於自動成交／空倉判斷。"
                     if ownerdraw_preview else
                     "現在沒有持倉：這是第一筆持倉會出現的位置" if empty else
                     "唯一 MT5 Trade 持倉的原生欄位交集；"
                     "SL 雙擊候選，仍須黃框人工確認")
                )
            out.scanned=view.item_count()
    except Exception as exc:
        out.warnings=(f"持倉列表無法安全辨識：{exc}",)
        said=str(exc) if isinstance(exc,ValueError) else "持倉清單讀不出來；請在只有一筆持倉時再尋找一次"
        for key,_ in targets:
            out.reasons[key]=(
                "平倉圖示要自己指；請用手動校準" if key=="position_close_button"
                else said)
        out.candidates.clear()
    return out


def select_broker_main_window(
    selected, windows, platform, pid_lookup, *, binding_pattern=None
):
    """Choose one visible native broker main HWND, never its modify dialog.

    Regex-based window.find can return a modal whose title includes cTrader.
    Re-evaluate all visible bound windows instead of trusting that first hit.
    If there is not exactly one appropriate main HWND, fail closed.
    """
    windows=list(windows)
    bound_pids=set()
    try:
        selected_pid=pid_lookup(selected.handle)
        if selected_pid:
            bound_pids.add(selected_pid)
    except Exception:
        pass
    if binding_pattern:
        try:
            matched=re.compile(str(binding_pattern),re.I)
        except re.error:
            return None
        for win in windows:
            if matched.search(str(win.title or "")):
                try:
                    pid=pid_lookup(win.handle)
                    if pid:
                        bound_pids.add(pid)
                except Exception:
                    pass
    if not bound_pids:
        return None
    main=[]
    for win in windows:
        try:
            if pid_lookup(win.handle) not in bound_pids:
                continue
        except Exception:
            continue
        title=str(win.title or "")
        is_gooey_title=(
            str(platform).strip().casefold()=="gooeytrade"
            or "gooeytrade" in str(binding_pattern or "").casefold()
        )
        if is_gooey_title:
            # Old GooeyTrade calibration is stored under the current cTrader
            # platform label; use the bound native title to select its main
            # window family instead of rejecting it as a non-cTrader title.
            from .windows import GOOEY_MAIN_TITLE
            valid=bool(re.match(GOOEY_MAIN_TITLE,title,re.I))
        elif platform=="cTrader":
            # Terminal title is sometimes suffixed by workspace/account text.
            # Never allow "Modify order or position - cTrader" or tooltips.
            from .windows import CTRADER_MAIN_TITLE
            valid=bool(re.match(CTRADER_MAIN_TITLE,title,re.I))
        else:
            # MT5's native terminal caption can omit the active chart suffix
            # (for example when charts are tiled). The account-number prefix
            # identifies its main window; order/position dialogs start with
            # their own localized titles and are excluded.
            valid=bool(re.match(r"^\s*\d+\s*[-–]\s*\S",title,re.I))
        if valid:
            main.append(win)
    return main[0] if len(main)==1 else None


_MT5_COLUMNS=("持倉清單有欄位被藏起來：在 MT5 的持倉清單上按右鍵，把「欄位（Columns）」裡的"
              "交易量、價位、止損、止盈都打開，再尋找一次")


def select_modify_dialog(main,windows,platform,pid_lookup,*,count=None):
    """Identify one already OPEN native modify dialog of the SAME process.
    count: a list that gets how many there are (none, or more than one)."""
    candidates=[]
    main_pid=pid_lookup(main.handle)
    for win in windows:
        if win.handle==main.handle or pid_lookup(win.handle)!=main_pid:
            continue
        title=str(win.title or "")
        if platform=="cTrader":
            valid=bool(re.search(r"modif.*(?:position|order)|(?:position|order).*modif|修改.*(?:持倉|訂單)",title,re.I))
        else:
            # Avoid the normal New Order launcher: 'Order: XAUUSD' alone is
            # NOT enough to certify a position-modification dialog.
            valid=bool(re.search(
                r"modif|修改|變更持倉|position.*edit|"
                r"^(?:持倉|持仓|position)\s*:\s*#?\d{5,}\s+(?:buy|sell)\b",
                title,re.I))
        if valid:candidates.append(win)
    if count is not None:count.append(len(candidates))
    return candidates[0] if len(candidates)==1 else None


def scan_open_modify_dialog(handle: int,platform: str, targets):
    from pywinauto import Desktop
    requested=tuple(targets)
    # UIA generic rules require a "modify" named ancestor even when the
    # already-selected popup is itself the modify dialog. Scan ONLY exact
    # known controls there to avoid false 0/3 and 12-second timeouts.
    report=ScanReport(platform,requested)
    if platform in {"MT5","BYBIT MT5","原版MT5"}:
        # Native MT5 position modify dialog: live verified Win32 IDs:
        # 10334=Stop Loss PRICE, 10336=Take Profit PRICE,
        # 10351=Modify button (may be disabled before value changes).
        # Do NOT confuse IDs 10423/10345, which are PIPS fields.
        root=Desktop(backend="win32").window(handle=handle)
        native_controls=root.descendants()
        report.scanned=len(native_controls)
        mapping={
            "position_sl_input":("Edit",10334),
            "position_tp_input":("Edit",10336),
            "position_modify_confirm":("Button",10351),
        }
        for key,_ in requested:
            if key not in mapping:continue
            kind,control_id=mapping[key]
            matches=[]
            for control in native_controls:
                try:
                    if control.class_name()!=kind or control.control_id()!=control_id:
                        continue
                    rect=control.rectangle()
                    if rect.width()<=30 or rect.height()<=12:continue
                    matches.append(rect)
                except Exception:
                    continue
            if len(matches)==1:
                rect=matches[0]
                report.candidates[key]=Candidate(
                    key,(rect.left,rect.top,rect.right,rect.bottom),
                    "MT5 修改持倉視窗唯一原生控制項 ID "
                    +str(control_id)+("；按鈕可能暫時不可按，僅預覽校準"
                    if key=="position_modify_confirm" else "；價格欄，非點數欄；需人工確認")
                )
                report.reasons.pop(key,None)
        return report
    # In a cTrader Modify position modal, the first numeric box below
    # each Stop loss/Take profit heading contains PIPS, not the PRICE.
    # Only propose the second vertically aligned Edit as a LOW-confidence
    # price candidate after seeing both unique heading labels. The user
    # must preview and approve its rectangle; never save automatically.
    if platform=="cTrader":
        root=Desktop(backend="uia").window(handle=handle)
        all_controls=root.descendants()
        report.scanned=len(all_controls)
        labels={}
        for key,aid in (
            ("position_sl_input","CheckBoxStopLoss_AId"),
            ("position_tp_input","CheckBoxTakeProfit_AId"),
        ):
            headings=[]
            for node in all_controls:
                try:
                    if (node.is_visible()
                        and str(node.element_info.control_type)=="CheckBox"
                        and str(node.element_info.automation_id)==aid
                        and (key!="position_tp_input"
                             or str(node.window_text() or "").strip().casefold()
                                =="take profit 1")):
                        headings.append(node.rectangle())
                except Exception:
                    pass
            if len(headings)==1:labels[key]=headings[0]
        # Measured at Windows' 125 %; the distances grow and shrink with it.
        from .windows import windows_scale
        scale=windows_scale(handle,default=1.25)/1.25
        less,more=min(scale,1),max(scale,1)
        for key in ("position_sl_input","position_tp_input"):
            if key in dict(requested):
                report.reasons[key]=(
                    "修改視窗裡的止損／止盈價格欄位置不能確定；"
                    "請確認上面有 Stop loss 和 Take profit 1 兩個勾選框，再尋找一次")
        if len(labels)==2:
            for key,heading in labels.items():
                center_x=(heading.left+heading.right)//2
                other=next(v for k,v in labels.items() if k!=key)
                other_center=(other.left+other.right)//2
                candidates=[]
                for ctrl in all_controls:
                    try:
                        if (not ctrl.is_visible()
                            or str(ctrl.element_info.control_type)!="Edit"
                            or str(ctrl.element_info.automation_id)!="SpinnerContent_AId"):
                            continue
                        rect=ctrl.rectangle()
                        x=(rect.left+rect.right)//2
                        if (abs(x-center_x)<abs(x-other_center)
                            and abs(x-center_x)<=165*more
                            and heading.bottom<=rect.top<=heading.bottom+75*more):
                            candidates.append(rect)
                    except Exception:
                        pass
                candidates.sort(key=lambda x:(x.top,x.left))
                # Below header: 1st Edit -> Pips; 2nd Edit -> Price;
                # ambiguous pairs are left for manual coordinate capture.
                # (a box may be only as wide as its number, so a short Pips
                # one counts as a row too; a price is never that narrow)
                if (2<=len(candidates)<=4
                    and candidates[1].right-candidates[1].left>=35*less
                    and 19*less<=candidates[1].top-candidates[0].top<=40*more):
                    rect=candidates[1]
                    report.candidates[key]=Candidate(
                        key,(rect.left,rect.top,rect.right,rect.bottom),
                        "低信度：cTrader 修改視窗同欄第二個 Edit（價格，第一個是 Pips）；"
                        "請黃框確認後才儲存"
                    )
                    report.reasons.pop(key,None)
    # In cTrader the final action may be named Protect (not Modify).
    if platform=="cTrader" and "position_modify_confirm" in dict(requested):
        root=Desktop(backend="uia").window(handle=handle)
        buttons=[]
        for ctrl in root.descendants(control_type="Button"):
            try:
                if (ctrl.is_visible()
                    and str(ctrl.element_info.automation_id)=="ProtectButton_AId"
                    and str(ctrl.window_text() or "").strip().casefold()=="protect"):
                    buttons.append(ctrl)
            except Exception:
                continue
        if len(buttons)==1:
            rect=buttons[0].rectangle()
            report.candidates["position_modify_confirm"]=Candidate(
                "position_modify_confirm",
                (rect.left,rect.top,rect.right,rect.bottom),
                "已開啟 cTrader 修改視窗的唯一 Protect/Modify 按鈕；"
                "僅黃框預覽，需人工確認"
            )
            report.reasons.pop("position_modify_confirm",None)
    return report
