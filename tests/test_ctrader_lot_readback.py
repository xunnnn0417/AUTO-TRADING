"""Offline regression for cTrader quantity UIA display (e.g. '0.01 Lots').
Synthetic native grid only; no broker mouse/keyboard access.
"""
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from trading_helper import products
from trading_helper.demo_broker_port import DemoUiBrokerPort
from trading_helper.auto_entry import DemoAccount, AutoEntryWorkflow
from trading_helper.windows import AutomationError


class Node:
    def __init__(self, kind, content, rect, aid=""):
        self.element_info=SimpleNamespace(control_type=kind,automation_id=aid)
        self.text=content
        self.r=SimpleNamespace(left=rect[0],top=rect[1],right=rect[2],bottom=rect[3])
        self.rectangle_calls=0
    def window_text(self):return self.text
    def rectangle(self):
        self.rectangle_calls+=1
        return self.r


class Grid(Node):
    headers=("symbol","quantity","direction","entry price","sl","tp","created (utc+0)")
    values=("GOLD","0.01 Lots","SELL","100.0","101.0","99.0","2025-01-01 00:00")
    def __init__(self, vals=None):
        super().__init__("DataGrid","",(0,0,1400,300))
        self.iface_grid=SimpleNamespace(CurrentRowCount=1)
        vals=vals or self.values
        self.heads=[
            Node("HeaderItem",key,(i*190,0,i*190+179,30))
            for i,key in enumerate(self.headers)
        ]
        self.row=Node("DataItem","",(0,60,1400,110))
        self.cells=[
            Node("Text",val,(i*190+10,70,i*190+160,92))
            for i,val in enumerate(vals)
        ]
        self.row.descendants=lambda: self.cells
    def descendants(self,control_type):
        if control_type=="DataItem":return [self.row]
        if control_type=="HeaderItem":return self.heads
        raise ValueError(control_type)


class CTraderLotReadbackTests(unittest.TestCase):
    def setUp(self):
        self.port=DemoUiBrokerPort(MagicMock(),lambda s:None)
        self.demo=DemoAccount("cTrader","11111111","Demo Broker",True,True)

    def test_single_and_plural_native_lots(self):
        for text,amount in [
            ("0.01 Lots","0.01"),
            ("1 Lot","1"),
            ("0.01 lots","0.01"),
            ("1.25","1.25"),
            ("1,25 Lots","1.25"),
            ("1.000,25 Lots","1000.25"),
        ]:
            with self.subTest(value=text):
                self.assertEqual(
                    self.port._ctrader_quantity_lots(text),Decimal(amount)
                )

    def test_native_grid_yields_confirmable_position_and_volume(self):
        grid=Grid()
        self.port._ctrader_grid=lambda *args:grid
        positions=self.port._ctrader_positions(
            "cTrader","internal",self.demo
        )
        self.assertEqual(len(positions),1)
        pos=positions[0]
        self.assertEqual(pos.volume,Decimal("0.01"))
        self.assertEqual(pos.direction,"SELL")
        self.assertEqual(pos.entry_price,Decimal("100.0"))
        self.assertEqual(pos.sl,Decimal("101.0"))
        self.assertEqual(pos.tp,Decimal("99.0"))
        self.assertTrue(all(cell.rectangle_calls==1 for cell in grid.cells))
        AutoEntryWorkflow._validate_position(
            pos,"cTrader","SELL",Decimal("0.01"),self.demo,"GOLD"
        )

    def places(self,row,grid=(0,0,1400,300),symbol="GOLD"):
        made=Grid((symbol,*Grid.values[1:]))
        made.row.r=Node("DataItem","",row).r
        made.cells=[Node("Text",c.text,(c.r.left,row[1]+10,c.r.right,row[1]+32)) for c in made.cells]
        made.r=Node("DataGrid","",grid).r if grid else None
        self.port._ctrader_grid=lambda *args:made
        found=self.port._ctrader_positions("cTrader","internal",self.demo)
        return found[0].symbol,list(self.port._ctrader_row_places.values())

    def test_the_line_s_place_is_kept_only_when_all_of_it_is_seen(self):
        self.assertEqual(self.places((0,60,1400,110)),("GOLD",[(950,60,1129,110)]))
        self.assertEqual(self.places((0,10,1400,60))[1],[])             # under the column names
        self.assertEqual(self.places((0,280,1400,330))[1],[])           # cut off at the bottom
        self.assertEqual(self.places((0,60,1400,110),grid=None),("GOLD",[]))    # never stops the reading
        # Scrolled out sideways: past the list's edge lies the order panel.
        self.assertEqual(self.places((0,60,1400,110),grid=(0,0,1050,300))[1],[(950,60,1050,110)])
        self.assertEqual(self.places((0,60,1400,110),grid=(0,0,960,300))[1],[])
        self.assertEqual(self.places((0,60,1400,110),grid=(1120,0,1400,300))[1],[])
        self.port._ctrader_row_places={("external","9"):(1,2,3,4),("internal","8"):(5,6,7,8)}
        self.places((0,280,1400,330))
        self.assertEqual(self.port._ctrader_row_places,{("external","9"):(1,2,3,4)})

    def test_an_index_under_a_learned_code_is_known(self):
        self.assertEqual(self.places((0,60,1400,110),symbol="NDX")[0],"NDX")
        with patch.dict(products._HELD_CODES,{"NDX":"NAS100"}):
            self.assertEqual(self.places((0,60,1400,110),symbol="NDX")[0],"NAS100")
        self.assertEqual(self.places((0,60,1400,110),symbol="US100.cash")[0],"US100.cash")

    def read(self,*headers):
        grid=Grid()
        for head,text in zip(grid.heads,headers):head.text=text
        self.port._ctrader_grid=lambda *args:grid
        return self.port._ctrader_positions("cTrader","internal",self.demo)

    def test_any_time_zone_cTrader_is_set_to(self):
        names=("Symbol","Quantity","Direction","Entry price","SL","TP")
        usual=self.read(*names,"Created (UTC+0)")
        for zone in ("UTC+8","UTC-5","UTC+5:30","UTC"):
            with self.subTest(zone=zone):
                self.assertEqual(self.read(*names,f"Created ({zone})"),usual)

    def test_a_chinese_cTrader_is_named(self):
        with self.assertRaisesRegex(AutomationError,"English"):
            self.read("交易品种","数量","方向","建仓价","止损","止盈","已创建 (UTC+8)")

    def test_no_quantity_parse_of_arbitrary_units(self):
        for raw in (
            "0.01 Lots USD", "0.01 EUR", "Lots 0.01",
            "abc Lots", "0.01% Lots", "0.01xLots", "",
            "1e999 Lots", "-1 Lots","0 Lots",
        ):
            with self.subTest(raw=raw),self.assertRaises(AutomationError):
                self.port._ctrader_quantity_lots(raw)

    def test_price_parser_remains_strict(self):
        with self.assertRaisesRegex(AutomationError,"不可辨識"):
            self.port._decimal("4170.90 Lots")
        self.assertEqual(self.port._decimal("4170.90"),Decimal("4170.90"))

    def test_native_grid_rejects_bad_quantity_before_confirming(self):
        vals=list(Grid.values)
        vals[1]="0.01 Something"
        self.port._ctrader_grid=lambda *args:Grid(tuple(vals))
        with self.assertRaises(AutomationError):
            self.port._ctrader_positions("cTrader","internal",self.demo)


if __name__=="__main__":
    unittest.main()
