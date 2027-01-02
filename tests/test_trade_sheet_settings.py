"""Sheet settings are exercised against bounded, isolated fake workbooks."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

from trading_helper.models import ValidationError
from trading_helper.sheet_preferences import (
    product_label, read_trade_settings, redraw_expected_sl, write_trade_setting,
)


class FakePreferencesReader:
    def __init__(self):
        self.values={"A4":"階段甲","C2":"否","B6":"否","E14":"是"}
        self.stages=["階段甲","", "真金階段"]
        self.writes=[]
        self.formula_cell=None
        self.bad_readback=False
        self.product_list=None      # D2 dropdown items; None = old sheet without one
        self.calc={"B42":"","B46":""}   # 運算區: 商品列 / 點數倍數 (blank = gold)
        self.ws=SimpleNamespace(id=42,title="計算區",spreadsheet=SimpleNamespace(
            fetch_sheet_metadata=self.metadata,values_get=self.options))
    def _open_gspread_worksheet(self,config):return self.ws
    def _run_gspread(self,operation):return operation()
    def metadata(self,params):
        assert params['ranges']==["'計算區'!"+c for c in ("A4","C2","B6","E14","D2","B2")]
        blocks=[]
        for ref,(row,col) in {"A4":(3,0),"C2":(1,2),"B6":(5,1),"E14":(13,4)}.items():
            rule=({"type":"ONE_OF_RANGE","values":[{"userEnteredValue":"='階段來源'!$E$1:$E$3"}]}
                  if ref=="A4" else {"type":"ONE_OF_LIST","values":[{"userEnteredValue":"是"},{"userEnteredValue":"否"}]})
            entered={"formulaValue":"=SOME_FORMULA()"} if self.formula_cell==ref else {"stringValue":self.values[ref]}
            blocks.append({"startRow":row,"startColumn":col,"rowData":[{"values":[{
                "formattedValue":self.values[ref],"userEnteredValue":entered,"dataValidation":{"condition":rule}}]}]})
        product=self.values.get("D2","黃金")
        d2={"formattedValue":product,"userEnteredValue":(
            {"formulaValue":"=X()"} if self.formula_cell=="D2" else {"stringValue":product})}
        if self.product_list is not None:
            d2["dataValidation"]={"condition":{"type":"ONE_OF_LIST","values":[
                {"userEnteredValue":v} for v in self.product_list]}}
        blocks.append({"startRow":1,"startColumn":3,"rowData":[{"values":[d2]}]})
        return {"sheets":[{"properties":{"sheetId":42},"data":blocks}]}
    def options(self,reference):
        assert reference=="'階段來源'!$E$1:$E$3"
        return {"values":[[v] for v in self.stages]}
    def read_a1_values(self,config,refs):
        source=self.calc if config.get("worksheet")=="運算區" else self.values
        return {ref:str(source.get(ref,"")) for ref in refs}
    def write_a1_values(self,config,values):
        self.writes.append(deepcopy(values))
        if not self.bad_readback:self.values.update(values)


class TradeSheetSettingsTests(unittest.TestCase):
    def setUp(self):
        self.reader=FakePreferencesReader()
        self.config={"mode":"service_account","data_layout":"cells"}
    def read(self):return read_trade_settings(self.reader,self.config)
    def test_reads_actual_stages_and_yes_no_flags_without_writing(self):
        settings=self.read()
        self.assertEqual(settings.stage,"階段甲")
        self.assertEqual(settings.stage_options,("階段甲","真金階段"))
        self.assertEqual(settings.rules,{"C2":False,"B6":False,"E14":True})
        self.assertEqual(self.reader.writes,[])
    def test_each_rule_changes_only_its_cell_then_reads_back(self):
        for cell in ("C2","B6","E14"):
            with self.subTest(cell=cell):
                expected=self.read()
                target=not expected.rules[cell]
                fresh=write_trade_setting(self.reader,self.config,expected,cell,target)
                self.assertEqual(self.reader.writes[-1],{cell:"是" if target else "否"})
                self.assertEqual(fresh.rules[cell],target)
    def test_stage_uses_original_dropdown_and_only_writes_a4(self):
        fresh=write_trade_setting(self.reader,self.config,self.read(),"A4","真金階段")
        self.assertEqual(fresh.stage,"真金階段")
        self.assertEqual(self.reader.writes,[{"A4":"真金階段"}])
    def test_rejects_stale_snapshot_invalid_target_and_formula_cells(self):
        expected=self.read();self.reader.values["B6"]="是"
        with self.assertRaises(ValidationError):write_trade_setting(self.reader,self.config,expected,"C2",True)
        for cell,value in (("D6","4000"),("A4","不存在階段"),("C2","是")):
            with self.subTest(cell=cell),self.assertRaises(ValidationError):
                write_trade_setting(self.reader,self.config,self.read(),cell,value)
        self.reader.formula_cell="E14"
        with self.assertRaises(ValidationError):self.read()
        self.assertEqual(self.reader.writes,[])
    def test_product_lists_gold_and_built_in_indices_from_the_d2_dropdown(self):
        self.reader.product_list=["黃金","NAS100","US30","白銀","1lot/1usd","SPX500"]
        settings=self.read()
        self.assertEqual((settings.product,settings.product_options),("黃金",("黃金","NAS100","US30","SPX500")))
        self.reader.values["D2"]="白銀"            # shown as it is, first
        self.assertEqual(self.read().product_options,("白銀","黃金","NAS100","US30","SPX500"))
        self.reader.product_list=None              # old sheet: no dropdown, nothing to pick
        self.assertEqual((self.read().product,self.read().product_options),("白銀",()))
        self.assertEqual(self.reader.writes,[])
    def test_product_writes_only_d2_then_reads_back(self):
        self.reader.product_list=["黃金","NAS100"]
        fresh=write_trade_setting(self.reader,self.config,self.read(),"D2","NAS100")
        self.assertEqual(self.reader.writes,[{"D2":"NAS100"}])
        self.assertEqual(fresh.product,"NAS100")
        for value in ("白銀","US30"):              # not in this sheet's list
            with self.subTest(value=value),self.assertRaises(ValidationError):
                write_trade_setting(self.reader,self.config,self.read(),"D2",value)
        self.reader.formula_cell="D2"              # a formula is never overwritten
        self.assertEqual(self.read().product_options,())
        with self.assertRaises(ValidationError):
            write_trade_setting(self.reader,self.config,self.read(),"D2","黃金")
        self.reader.formula_cell=None;self.reader.bad_readback=True
        with self.assertRaises(ValidationError):
            write_trade_setting(self.reader,self.config,self.read(),"D2","黃金")
        self.assertEqual(self.reader.writes,[{"D2":"NAS100"},{"D2":"黃金"}])
    def test_new_product_draws_expected_sl_from_its_own_range(self):
        from decimal import Decimal as D
        class Pick:
            def __init__(self,slot):self.slot=slot
            def randrange(self,count):return self.slot%count
        config={**self.config,"columns":{"original_sl_points":"E4","expected_sl_points":"E6"}}
        self.reader.values.update(E4="-7.50",E6="-70.5")      # back to gold: old index value
        value,bounds=redraw_expected_sl(self.reader,config,"黃金",rng=Pick(0))
        self.assertEqual((value,bounds),(D("-10.00"),(D("-10.00"),D("-7.50"))))
        self.assertEqual(self.reader.writes,[{"E6":"-10.00"}])
        self.reader.values.update(E4="-68.42");self.reader.calc={"B42":"2","B46":"8.19"}
        for slot in range(0,3000,97):                          # NAS100: range × 8.19
            value,bounds=redraw_expected_sl(self.reader,config,"NAS100",rng=Pick(slot))
            self.assertEqual(bounds,(D("-88.89"),D("-68.42")))
            self.assertTrue(bounds[0]<=value<=bounds[1])
            self.assertEqual(self.reader.values["E6"],format(value,"f"))
        self.reader.writes.clear()
        self.reader.calc={"B42":"","B46":""}                   # index without its 倍數
        with self.assertRaises(ValidationError):redraw_expected_sl(self.reader,config,"NAS100")
        self.reader.values["E4"]=""                            # no 原始止損: leave E6 alone
        self.assertIsNone(redraw_expected_sl(self.reader,config,"黃金"))
        self.assertEqual(self.reader.writes,[])
        self.reader.values["E4"]="-7.50";self.reader.bad_readback=True
        with self.assertRaises(ValidationError):redraw_expected_sl(self.reader,config,"黃金")
        self.assertEqual(len(self.reader.writes),1)            # never written twice
        self.assertEqual((product_label("黃金"),product_label("NAS100")),("GOLD","NAS100"))
    def test_failed_readback_is_not_reported_as_success_or_automatically_rewritten(self):
        self.reader.bad_readback=True
        with self.assertRaises(ValidationError):write_trade_setting(self.reader,self.config,self.read(),"C2",True)
        self.assertEqual(self.reader.writes,[{"C2":"是"}])
    def test_metadata_failure_and_wrong_mode_never_write(self):
        self.reader.ws.spreadsheet.fetch_sheet_metadata=MagicMock(side_effect=OSError("offline"))
        with self.assertRaises(OSError):self.read()
        for mode in ("csv",):
            with self.assertRaises(ValidationError):read_trade_settings(self.reader,{"mode":mode,"data_layout":"cells"})
        self.assertEqual(self.reader.writes,[])

    def test_unsupported_or_unbounded_stage_sources_are_rejected_before_range_fetch(self):
        for reference in ("='來源'!E:E","=INDIRECT(A1)","='來源'!A1:Z1000"):
            with self.subTest(reference=reference):
                reader=FakePreferencesReader();original=reader.metadata
                def metadata(params):
                    result=original(params)
                    result['sheets'][0]['data'][0]['rowData'][0]['values'][0]['dataValidation']['condition']['values']=[{'userEnteredValue':reference}]
                    return result
                reader.ws.spreadsheet.fetch_sheet_metadata=metadata
                reader.ws.spreadsheet.values_get=MagicMock()
                with self.assertRaises(ValidationError):read_trade_settings(reader,self.config)
                reader.ws.spreadsheet.values_get.assert_not_called()
                self.assertEqual(reader.writes,[])
