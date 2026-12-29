"""M09 共用配置。金额用元，比例用小数，期限注明单位。"""
import re
from copy import deepcopy

# 默认值、最小值、最大值、说明。默认值的类型决定是否允许小数。
FIELDS = {
    "Own": (500000., 1., 1e12, "自有本金"),
    "Bank": (300000., 0, 1e12, "银行借款"),
    "Ordinary": (0., 0, 1e12, "普通账户现金"),
    "FacilityLimit": (1350000., 0, 1e12, "唯一授信上限"),
    "Frozen": (0., 0, 1e12, "冻结额度"),
    "BankRate": (.04, 0, 1, "银行年息"),
    "BrokerRate": (.04, 0, 1, "券商年息"),
    "BankDays": (365, 1, 366, "银行计息天数"),
    "BrokerDays": (360, 1, 366, "券商计息天数"),
    "SettlementDay": (20, 1, 28, "月结日"),
    "Months": (6, 1, 6, "合约月数"),
    "LeadDays": (2, 0, 120, "主动提前还款交易日"),
    "Margin": (1., .01, 10, "融资保证金比例"),
    "Warning": (1.5, 1, 10, "警戒线"),
    "Danger": (1.3, 1, 10, "平仓风险线"),
    "Release": (1.4, 1, 10, "平仓解除线"),
    "Transfer": (3., 1, 20, "提取线"),
    "VolWindow": (60, 2, 2000, "风险收益率窗口"),
    "RiskWindow": (40, 2, 2000, "组合波动观察窗口"),
    "AnnualDays": (252, 1, 366, "年化天数"),
    "Power": (.5, 0, 4, "逆波动权重指数"),
    "RebalanceThreshold": (.1, 0, 1, "完整调仓偏差"),
    "Drawdown": (.08, .0001, 1, "日保护回撤"),
    "FastWindow": (40, 1, 2000, "短均线"),
    "SlowWindow": (100, 2, 2000, "长均线"),
    "Commission": (.0001, 0, .1, "双向佣金"),
    "Minimum": (5., 0, 10000, "最低佣金"),
    "Slippage": (.0005, 0, .1, "单边滑点"),
    "Stamp": (.0005, 0, .1, "股票卖出印花税"),
    "TransferFee": (.00001, 0, .1, "股票双向过户费"),
}

ASSETS = {
    "159985.XSHE": dict(name="豆粕", kind="fund", finance=False, haircut=.9, lot=100),
    "511090.XSHG": dict(name="30年国债", kind="fund", finance=True, haircut=.9, lot=100),
    "512890.XSHG": dict(name="红利低波", kind="fund", finance=True, haircut=.9, lot=100),
    "513100.XSHG": dict(name="纳指", kind="fund", finance=True, haircut=.9, lot=100),
    "518880.XSHG": dict(name="黄金", kind="fund", finance=True, haircut=.9, lot=100),
    "600900.XSHG": dict(name="长江电力", kind="stock", finance=True, haircut=.7, lot=100),
}

def key(field, code):
    return field + "_" + code.replace(".", "_")


def catalog(assets):
    fields = dict(FIELDS)
    for code, item in assets.items():
        if not re.fullmatch(r"[0-9]{6}\.X(SHE|SHG)", code) or not isinstance(item, dict):
            raise ValueError("invalid asset")
        if (set(item) != {"name","kind","finance","haircut","lot"}
                or item["kind"] not in ("stock","fund") or type(item["finance"]) is not bool
                or not isinstance(item["name"], str) or not item["name"].strip()
                or type(item["lot"]) is not int or type(item["haircut"]) not in (int,float)
                or not 0 <= item["haircut"] <= 1 or not 1 <= item["lot"] <= 100000):
            raise ValueError("invalid metadata for " + code)
        fields[key("Haircut",code)] = (float(item["haircut"]), 0, 1, "担保折算率")
        fields[key("Lot",code)] = (item["lot"], 1, 100000, "整手单位")
        if item["finance"]:
            fields[key("Limit",code)] = (1e12, 0, 1e12, "单券限额，仍受总授信约束")
    return fields


def normalize(raw):
    if (not isinstance(raw, dict) or raw.get("project_id","m09") not in ("m09","strategy-004")
            or set(raw)-{"project_id","assets","universe","parameters","scenario_id"}):
        raise ValueError("invalid M09 configuration")
    assets = deepcopy(ASSETS)
    extra = raw.get("assets", {})
    if not isinstance(extra,dict):
        raise ValueError("invalid assets")
    assets.update(extra)
    fields = catalog(assets)
    if assets["159985.XSHE"]["finance"]:
        raise ValueError("159985.XSHE requires cash")
    pool = raw.get("universe", list(ASSETS))
    if (not isinstance(pool,list) or not pool or any(not isinstance(s,str) for s in pool)
            or len(set(pool)) != len(pool) or set(pool)-set(assets)):
        raise ValueError("invalid asset pool")
    values = raw.get("parameters", {})
    if not isinstance(values,dict) or set(values)-set(fields):
        raise ValueError("unknown M09 parameter")
    if "scenario_id" in raw and (set(values) != set(fields) or "universe" not in raw
                                 or not set(ASSETS) <= set(extra)):
        raise ValueError("incomplete M09 scenario")
    p = {}
    for name,(default,low,high,_) in fields.items():
        v = values.get(name,default)
        if (type(v) not in (int,float) or not low <= v <= high
                or (type(default) is int and type(v) is not int)):
            raise ValueError("invalid M09 " + name)
        p[name] = type(default)(v)
    if not (p["FastWindow"] < p["SlowWindow"]
            and p["Danger"] < p["Release"] <= p["Warning"] < p["Transfer"]
            and p["Ordinary"] <= p["Own"]+p["Bank"] and p["Frozen"] <= p["FacilityLimit"]):
        raise ValueError("conflicting M09 parameters")
    result = dict(project_id=raw.get("project_id","m09"), universe=sorted(pool), assets=assets, parameters=p)
    if "scenario_id" in raw:
        result["scenario_id"] = raw["scenario_id"]
    return result


class Settings:
    def __init__(self, raw=None):
        self.data = normalize({} if raw is None else raw)
        self.__dict__.update(self.data["parameters"])
        self.codes = tuple(self.data["universe"])
        self.n = len(self.codes)
        self.items = [self.data["assets"][s] for s in self.codes]
        self.haircuts = [getattr(self,key("Haircut",s)) for s in self.codes]
        self.lots = [getattr(self,key("Lot",s)) for s in self.codes]
        self.caps = [getattr(self,key("Limit",s),0.) for s in self.codes]
        self.warm = max(self.SlowWindow,self.VolWindow+1,self.RiskWindow+1)
        self.cash = self.Own + self.Bank

    def describe(self):
        units = {"Own":"元","Bank":"元","Ordinary":"元","FacilityLimit":"元","Frozen":"元",
                 "Minimum":"元","Months":"自然月","LeadDays":"交易日","SettlementDay":"每月日期",
                 "BankDays":"自然日","BrokerDays":"自然日","AnnualDays":"交易日","Power":"指数",
                 "Lot":"股或份","Limit":"元"}
        links = {"FastWindow":"短线小于长线","SlowWindow":"短线小于长线",
                 "Ordinary":"不超过本金与银行贷款合计","Frozen":"不超过授信"}
        for k in ("Danger","Release","Warning","Transfer"):
            links[k] = "风险线小于解除线，解除线不高于警戒线，警戒线小于提取线"
        return {name:dict(default=d,minimum=lo,maximum=hi,description=desc,expandable=True,
                          unit=units.get(name.split("_")[0],"交易日" if name.endswith("Window") else "比例"),
                          constraint=links.get(name,"按范围及所属证券生效"),
                          type="整数" if type(d) is int else "数值")
                for name,(d,lo,hi,desc) in catalog(self.data["assets"]).items()}
