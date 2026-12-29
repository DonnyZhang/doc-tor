"""Document Ontology Dissector: entity properties, link states, rules, and constraints.

Works deterministically offline on arbitrary Chinese and English plain text / Markdown
documents (zero external LLM required), and optionally enriches results when a real
``LLMProvider`` is configured.
"""

from __future__ import annotations

import logging
import re
import unicodedata
import uuid
from typing import Any

from doc_tor.llm.base import LLMProvider
from doc_tor.llm.local import HeuristicLLMProvider
from doc_tor.models.document import Chunk, Document
from doc_tor.models.ontology import (
    EntityInstance,
    ExtractionResult,
    LinkStatus,
    OntologyConstraint,
    OntologyRule,
    RelationLink,
)
from doc_tor.ontology.extractor import merge_properties
from doc_tor.storage.graph import normalize_entity_name

logger = logging.getLogger(__name__)

_SENTENCE_SPLIT_RE = re.compile(
    r"[。！？!?;\n]+|(?<!\d)\.(?!\d)\s+(?=[A-Z0-9\[【「])"
)
_CODE_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_HEADING_RE = re.compile(r"^\s*#{1,6}\s+(.+?)\s*$")
_PAGE_HEADING_RE = re.compile(r"^(?:page\s+\d+|第\s*\d+\s*[页頁])$", re.IGNORECASE)
_BRACKET_ENTITY_RE = re.compile(r"[【「《]([^】」》]{2,28})[】」》]")
_KV_LINE_RE = re.compile(
    r"^\s*(?:[-*+•]|\d+[.)、])?\s*"
    r"(?:\*\*)?([A-Za-z\u4e00-\u9fff][A-Za-z0-9_\-\u4e00-\u9fff\s/]{0,24}?)(?:\*\*)?"
    r"\s*[:：]\s*(.+?)\s*$"
)
_MD_TABLE_ROW_RE = re.compile(r"^\s*\|(.+)\|\s*$")
_MD_TABLE_SEP_RE = re.compile(r"^\s*\|[\s:\-|]+\|\s*$")

# Reporting entity definition in financial/legal filings: "本文件包括<Entity>（「本行」）..."
_REPORTING_ENTITY_RE = re.compile(
    r"(?:本文件包括|本報告涵蓋|本报告涵盖)\s*"
    r"([\u4e00-\u9fffA-Za-z0-9（）()]{3,30}(?:有限公司|股份有限公司|集團|集团|銀行|银行))"
    r"[（(]「?(?:本行|本公司|本集團|本集团)"
)
_REPORTING_ENTITY_ALT_RE = re.compile(
    r"(?:(?:本行|本公司)\s+|(?<=^)|(?<=\n))"
    r"([\u4e00-\u9fff]{3,24}(?:有限公司|股份有限公司))"
    r"(?:\s+於\d{4}年|\s*20\d{2}年|\s|$)"
)

# Flattened PDF regulatory/financial percentage ratio table rows (works inline after chunking):
# e.g. "5 & 5a CET1比率(%) 17.0" / "17 流動性覆蓋比率(%) 135.9" / "26 最低槓桿比率規定(%) 3.0"
_PDF_PCT_TABLE_ROW_RE = re.compile(
    r"(?<![A-Za-z\u4e00-\u9fff])"
    r"(?P<label>(?:[A-Z]{2,6}\d?|[\u4e00-\u9fff])[\u4e00-\u9fffA-Za-z0-9()（）「」\-]{1,26}?)\s*"
    r"\(%\)\s*(?:\d\s+)?(?P<val>\d+(?:\.\d+)?)"
)
_PILLAR1_MIN_CAP_RE = re.compile(
    r"最低資本規定.*?(?:風險加權數額|RWA)\s*(?P<pct>\d+(?:\.\d+)?)%\s*的第一支柱"
)

# Financial / operational KPI bullet lines (CN Traditional & Simplified):
# "– 除稅前利潤上升40%至993.53億港元（2025年上半年為711.88億港元）"
# "– 普通股權一級比率為17%（2025年底為19.1%）"
_ZH_KPI_BULLET_RE = re.compile(
    r"^\s*[–—\-*•]\s*"
    r"(?P<metric>[\u4e00-\u9fffA-Za-z0-9（）()「」]{2,28}?)"
    r"(?:(?:上升|增長|增长|增加|下降|減少|减少|下跌)\s*(?P<delta>\d+(?:,\d+)*(?:\.\d+)?%)\s*至|"
    r"(?:為|为|達|达|維持在|维持在|錄得|录得))\s*"
    r"(?P<val>\d+(?:,\d+)*(?:\.\d+)?\s*(?:%|億港元|亿港元|百萬港元|百万港元|億美元|亿美元|"
    r"萬億元|万亿元|億元|亿元|港元|美元|個基點|个基点|bps))"
    r"(?:\s*[（(](?P<prior>[^）)]{2,40})[）)])?"
)

# Inline property attribution: "订单的单笔金额为 50000 元" / "订单状态为待支付"
_INLINE_ZH_PROP_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z][A-Za-z0-9_\-\u4e00-\u9fff]{1,14})的"
    r"([\u4e00-\u9fffA-Za-z][A-Za-z0-9_\-\u4e00-\u9fff]{1,12})"
    r"(?:为|為|是|设为|設為|默认(?:为)?|默認(?:為)?)\s*([^，,。；;]{1,36})"
)

# Conditional rules (CN Simplified & Traditional, avoiding "若干", plus EN)
_ZH_COND_RULE_RE = re.compile(
    r"(?:如果|倘若|倘|若(?!干)|仅当|僅當|一旦|凡是|如有|当(?=[A-Za-z\u4e00-\u9fff])|當(?=[A-Za-z\u4e00-\u9fff]))\s*"
    r"(?P<cond>[^。！？;]{2,90}?)(?:时|時|的)?\s*[，,]\s*"
    r"(?:则|則|就|将|將|应|應|应当|應當|必须|必須|需要|自动|自動|禁止|不得|概|則會|则会)?\s*"
    r"(?P<act>[^。！？;]{3,140})"
)
_EN_COND_RULE_RE = re.compile(
    r"\b(?:if|when|whenever|once)\s+(?P<cond>[^,.;]{3,90}?)\s*,\s*(?P<act>[^.;]{4,140})",
    re.IGNORECASE,
)

# State transitions (CN & EN)
_ZH_STATE_TRANS_RE = re.compile(
    r"(?:从|由)\s*[「『【\"']?(?P<src>[\u4e00-\u9fffA-Za-z0-9_\-]{2,20})[」』】\"']?\s*"
    r"(?:流转|变更|切换|转换|变更为|进入|更新)(?:为|到|至)\s*"
    r"[「『【\"']?(?P<dst>[\u4e00-\u9fffA-Za-z0-9_\-]{2,20})[」』】\"']?"
)
_EN_STATE_TRANS_RE = re.compile(
    r"\btransitions?\s+from\s+['\"`]?([A-Za-z0-9_\- ]{2,24})['\"`]?\s+to\s+"
    r"['\"`]?([A-Za-z0-9_\- ]{2,24})['\"`]?",
    re.IGNORECASE,
)

# Link relation patterns (subject, relation verb, object)
_ZH_LINK_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?P<src>[\u4e00-\u9fffA-Za-z0-9_\-]{2,14}?)\s*"
            r"(?:必须|应当|需要|需)?(?:由|经由|通过)\s*"
            r"(?P<tgt>[\u4e00-\u9fffA-Za-z0-9_\-]{2,14}?)\s*"
            r"(?:审批|审核|校验|风控|批准)"
        ),
        "APPROVED_BY",
    ),
    (
        re.compile(
            r"(?P<src>[\u4e00-\u9fffA-Za-z0-9_\-]{2,14}?)\s*"
            r"(?:(?:已|已经)?(?:废弃|下线|停用|淘汰)[，,]\s*)?"
            r"(?:已|已经)?被\s*(?P<tgt>[\u4e00-\u9fffA-Za-z0-9_\-]{2,14}?)\s*(?:替代|替换|取代)"
        ),
        "REPLACED_BY",
    ),
    (
        re.compile(
            r"(?:严禁|禁止|不得|不可|不允许)?\s*"
            r"(?P<src>[\u4e00-\u9fffA-Za-z0-9_\-]{2,14}?)\s*"
            r"(?:严禁|禁止|不得|不可|不允许|必须|应当|需要|计划|待|不再|已停止)?\s*"
            r"(?:直接)?(?:访问|直连|连接|读写|查询)\s*"
            r"(?P<tgt>[\u4e00-\u9fffA-Za-z0-9_\-]{2,14})"
        ),
        "ACCESSES",
    ),
    (
        re.compile(
            r"(?P<src>[\u4e00-\u9fffA-Za-z0-9_\-]{2,14}?)\s*"
            r"(?:严禁|禁止|不得|必须|应当|强制|需要|计划|不再|已停止)?\s*"
            r"(?:依赖|强依赖|基于)\s*"
            r"(?P<tgt>[\u4e00-\u9fffA-Za-z0-9_\-]{2,14}?)"
            r"(?=(?:完成|进行|实现|来|以|，|,|。|$))"
        ),
        "DEPENDS_ON",
    ),
    (
        re.compile(
            r"(?P<src>[\u4e00-\u9fffA-Za-z0-9_\-]{2,14}?)\s*"
            r"(?:严禁|禁止|不得|必须|应当|需要|计划|不再|已停止|通过|自动)?\s*"
            r"(?:调用|使用(?!价值|價值|者|进行|進行|寿命|壽命|权|權)|对接|触发)\s*"
            r"(?P<tgt>[\u4e00-\u9fffA-Za-z0-9_\-]{2,14}?)"
            r"(?=(?:完成|进行|实现|来|以|（|\(|，|,|。|$))"
        ),
        "USES",
    ),
    (
        re.compile(
            r"(?P<src>[\u4e00-\u9fffA-Za-z0-9_\-]{2,14}?)\s*"
            r"(?:属于|归属于|隶属于)\s*"
            r"(?P<tgt>[\u4e00-\u9fffA-Za-z0-9_\-]{2,14})"
        ),
        "PART_OF",
    ),
)

_EN_LINK_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\b(?P<src>[A-Z][A-Za-z0-9_\-]{1,24})\s+"
            r"(?:must\s+not|shall\s+not|cannot|must|shall|should|is\s+planned\s+to|no\s+longer)?\s*"
            r"(?:directly\s+)?(?:access|accesses|connect\s+to|query|queries)\s+"
            r"(?P<tgt>[A-Z][A-Za-z0-9_\-]{1,24})\b"
        ),
        "ACCESSES",
    ),
    (
        re.compile(
            r"\b(?P<src>[A-Z][A-Za-z0-9_\-]{1,24})\s+"
            r"(?:must\s+not|must|shall|should|no\s+longer|is\s+planned\s+to)?\s*"
            r"(?:depends?\s+on|requires?)\s+"
            r"(?P<tgt>[A-Z][A-Za-z0-9_\-]{1,24})\b"
        ),
        "DEPENDS_ON",
    ),
    (
        re.compile(
            r"\b(?P<src>[A-Z][A-Za-z0-9_\-]{1,24})\s+"
            r"(?:must\s+not|must|shall|should|no\s+longer|is\s+planned\s+to)?\s*"
            r"(?:uses?|calls?|triggers?)\s+"
            r"(?P<tgt>[A-Z][A-Za-z0-9_\-]{1,24})\b"
        ),
        "USES",
    ),
    (
        re.compile(
            r"\b(?P<src>[A-Z][A-Za-z0-9_\-]{1,24})\s+"
            r"(?:is\s+|was\s+)?replaced\s+by\s+"
            r"(?P<tgt>[A-Z][A-Za-z0-9_\-]{1,24})\b",
            re.IGNORECASE,
        ),
        "REPLACED_BY",
    ),
)

# Financial, corporate & regulatory stateful link patterns (Simplified & Traditional Chinese)
_ZH_SUBSIDIARY_RE = re.compile(
    r"(?:最終控股公司|最终控股公司)?\s*"
    r"(?P<child>[\u4e00-\u9fffA-Za-z0-9]{3,20}(?:有限公司|股份有限公司|銀行|银行))"
    r"(?:為|为)(?:(?:於|于)[\u4e00-\u9fff]{2,8}(?:註冊成立的|注册成立的))?"
    r"(?P<parent>[\u4e00-\u9fffA-Za-z0-9]{2,20}(?:有限公司|股份有限公司|集團|集团))"
    r"(?:間接|间接|直接)?持有(?:之|的)?(?:全資|全资)?(?:附屬機構|附属机构|附屬公司|附属公司)"
)
_ZH_DISPOSAL_RE = re.compile(
    r"(?:將|将)(?:其|旗下)?(?P<asset>[\u4e00-\u9fffA-Za-z0-9()（）.\- ]{2,34}?)"
    r"出售(?:予|给|給)(?P<buyer>[A-Za-z\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff()（）.\- ]{2,34}?)"
    r"(?=$|[。，,;；]|(?:聯屬|联属|所管理|的實體|的实体))"
)
_ZH_INTEGRATE_RE = re.compile(
    r"(?P<src>[\u4e00-\u9fffA-Za-z0-9]{2,24})(?:的)?[\u4e00-\u9fff、]{0,20}(?:業務|业务)"
    r"(?:則|则)?(?:將|将)?整合(?:至|到)(?P<tgt>[\u4e00-\u9fffA-Za-z0-9]{3,24})"
)
_ZH_STD_REPLACE_RE = re.compile(
    r"(?P<new>(?:HKFRS|HKAS|IFRS|IAS)\s*\d+(?:\.\d+)?)(?:[^。！？]{0,140}?)"
    r"(?:將|将)?(?:取代|替代|替換|替换)\s*(?P<old>(?:HKFRS|HKAS|IFRS|IAS)\s*\d+(?:\.\d+)?)"
)
_ZH_GOVERNED_BY_RE = re.compile(
    r"(?:乃)?(?:按照|根據|根据|遵照|遵守)"
    r"(?:香港會計師公會頒布之|香港)?《?(?P<reg>(?:HKFRS|HKAS|IFRS|IAS)\s*\d+|"
    r"[\u4e00-\u9fff（）()]{3,26}(?:條例|条例|規則|规则|準則|准则))》?"
)
_ZH_RESTRICTED_CASH_RE = re.compile(
    r"(?:不可動用|不可动用|受限制)(?:之|的)?(?:金額|金额|現金|现金)(?:為|为)\s*"
    r"(?P<val>\d+(?:,\d+)*(?:\.\d+)?\s*(?:億港元|亿港元|百萬港元|百万港元|億美元|亿美元|億元|亿元|萬元|万元|元))"
)

# Constraint patterns
_NUM_UNIT = (
    r"\d+(?:,\d+)*(?:\.\d+)?\s*(?:%|‰|bps|個基點|个基点|基點|基点|"
    r"ms|s|sec|seconds?|min|minutes?|h|hr|hours?|d|days?|"
    r"kb|mb|gb|tb|req/min|qps|tps|"
    r"億港元|亿港元|百萬港元|百万港元|億美元|亿美元|百萬美元|百万美元|"
    r"萬億元|万亿元|億元|亿元|萬元|万元|港元|美元|元|"
    r"次|位|個|个|條|条|天|小時|小时|分鐘|分钟|秒|字節|字节|個月|个月|年)?"
)
_RANGE_RE = re.compile(
    rf"(?P<lhs>[\u4e00-\u9fffA-Za-z0-9_.\- ]{{1,26}}?)\s*"
    rf"(?:必须|必須|应|應|应当|應當|须|須|維持在|维持在)?(?:为|為|在|介于|介於|限制在)?\s*"
    rf"(?P<lo>\d+(?:\.\d+)?%?)\s*(?:到|至|~|-|and)\s*(?P<hi>{_NUM_UNIT})\s*(?:之间|之間)?"
)
_MAX_RE = re.compile(
    rf"(?P<lhs>[\u4e00-\u9fffA-Za-z0-9_.\- ]{{1,28}}?)\s*"
    rf"(?:不得超过|不得超過|不能超过|不能超過|不超过|不超過|最多(?:为|為)?|上限(?:为|為)?|"
    rf"小于等于|小於等於|<=|≤|at\s+most|max(?:imum)?(?:\s+of)?)\s*"
    rf"(?P<val>{_NUM_UNIT})",
    re.IGNORECASE,
)
_MIN_RE = re.compile(
    rf"(?P<lhs>[\u4e00-\u9fffA-Za-z0-9_.\- ]{{1,28}}?)\s*"
    rf"(?:不得少于|不得少於|不得低于|不得低於|不少于|不少於|不低于|不低於|"
    rf"至少(?:为|為)?|最少(?:達到|达到|為|为)?|最低(?:为|為)?|下限(?:为|為)?|"
    rf"大于等于|大於等於|>=|≥|at\s+least|min(?:imum)?(?:\s+of)?)\s*"
    rf"(?P<val>{_NUM_UNIT})",
    re.IGNORECASE,
)
_LT_RE = re.compile(
    rf"(?P<lhs>[\u4e00-\u9fffA-Za-z0-9_.\- ]{{1,28}}?)\s*"
    rf"(?:必须|必須|应当|應當|应|應)?(?:小于|小於|<|less\s+than|under)\s*(?P<val>{_NUM_UNIT})",
    re.IGNORECASE,
)
_GT_RE = re.compile(
    rf"(?P<lhs>[\u4e00-\u9fffA-Za-z0-9_.\- ]{{1,28}}?)\s*"
    rf"(?:必须|必須|应当|應當|应|應)?(?:大于|大於|超过|超過|>|greater\s+than|exceeds?)\s*"
    rf"(?P<val>{_NUM_UNIT})",
    re.IGNORECASE,
)
_TEMPORAL_RE = re.compile(
    r"(?:必须在|必須在|需在|应当在|應當在|应在|應在|將於未來|将于未来|預期於|预期于|"
    r"於分類之日起計|于分类之日起计|有效期(?:为|為)?|超时(?:时间)?(?:为|為)?|within|ttl(?:\s+of)?)\s*"
    r"(?P<val>(?:\d+(?:\.\d+)?|一|兩|两|三|六|十二|十八)\s*"
    r"(?:秒|分钟|分鐘|小时|小時|天|工作日|个月|個月|年|ms|s|sec|seconds?|min|minutes?|hours?|days?))\s*(?:内|內)?",
    re.IGNORECASE,
)
_ENUM_RE = re.compile(
    r"(?P<lhs>[\u4e00-\u9fffA-Za-z0-9_.\- ]{1,24}?)\s*"
    r"(?:仅限|僅限|只能(?:为|為|取|取值)|取值范围(?:为)?|枚举值(?:为)?|must\s+be\s+one\s+of)\s*[:：]?\s*"
    r"(?P<vals>[^。！？;\n]{3,90})",
    re.IGNORECASE,
)
_UNIQUE_RE = re.compile(
    r"(?P<lhs>[\u4e00-\u9fffA-Za-z0-9_.\- ]{1,24}?)\s*"
    r"(?:必须|必須|应|應)?(?:全局唯一|唯一|不可重复|不可重複|不得重复|不得重複|must\s+be\s+unique)",
    re.IGNORECASE,
)
_REQUIRED_RE = re.compile(
    r"(?P<lhs>[\u4e00-\u9fffA-Za-z0-9_.\- ]{1,24}?)\s*"
    r"(?:为必填|為必填|必填|不能为空|不能為空|不可为空|不可為空|不得为空|不得為空|"
    r"is\s+required|must\s+not\s+be\s+(?:empty|null))",
    re.IGNORECASE,
)

# Precise prohibition matcher: excludes financial terms like "不可觀察" / "不可動用" / "不可能"
_PROHIBITED_RE = re.compile(
    r"严禁|嚴禁|禁止|不得|不允许|不允許|"
    r"不可(?!观察|觀察|避免|抗力|撤销|撤銷|分割|能|行|动用|動用|逆|计量|計量|靠|辨)|"
    r"\b(?:must\s+not|shall\s+not|forbidden|prohibited|cannot)\b",
    re.IGNORECASE,
)
_CONDITIONAL_CUE_RE = re.compile(
    r"如果|倘若|倘|若(?!干)|仅当|僅當|一旦|凡是|如有|有待[\u4e00-\u9fff]{1,12}批准|須待[\u4e00-\u9fff]{1,12}批准|"
    r"当(?=[A-Za-z\u4e00-\u9fff])|當(?=[A-Za-z\u4e00-\u9fff])|\b(?:if|when|whenever|only\s+when)\b",
    re.IGNORECASE,
)
_DEPRECATED_CUES = (
    "已废弃",
    "已廢棄",
    "废弃",
    "廢棄",
    "已下线",
    "已下線",
    "不再使用",
    "不再对接",
    "不再對接",
    "已停止",
    "已被",
    "完成出售",
    "deprecated",
    "no longer",
    "replaced by",
    "retired",
)
_PLANNED_CUES = (
    "计划",
    "計劃",
    "规划中",
    "規劃中",
    "待上线",
    "待上線",
    "二期",
    "拟接入",
    "擬接入",
    "預期將於",
    "预期将于",
    "將取代",
    "将取代",
    "planned",
    "upcoming",
    "future",
)
_REQUIRED_CUES = (
    "必须",
    "必須",
    "强制",
    "強制",
    "应当",
    "應當",
    "务必",
    "務必",
    "須待",
    "must ",
    "shall ",
    "required",
)
_SHOULD_CUES = ("建议", "建議", "推荐", "推薦", "尽量", "盡量", "should ", "recommended")
_MAY_CUES = ("允许", "允許", "可以", "支持", "may ", "allowed to")


def _has_prohibition(text: str) -> bool:
    return bool(_PROHIBITED_RE.search(text))


def _has_conditional(text: str) -> bool:
    return bool(_CONDITIONAL_CUE_RE.search(text))


def _normalize_chunk_text(raw: str) -> str:
    """Normalize Unicode (NFKC for Kangxi radicals) and join soft CJK PDF line wraps."""
    text = unicodedata.normalize("NFKC", raw)
    # Repair decimal and comma-separated numbers split by PDF spaces/linebreaks
    text = re.sub(r"(\d)\.\s+(\d)", r"\1.\2", text)
    text = re.sub(r"(\d),\s+(\d{3}\b)", r"\1,\2", text)
    lines = text.splitlines()
    merged: list[str] = []
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            merged.append("")
            continue
        is_structural = (
            line.startswith(("#", "-", "*", "•", "–", "—", "|", "【", "「"))
            or bool(re.match(r"^\d+[.)、\s]", line))
            or bool(_KV_LINE_RE.match(line))
        )
        if (
            merged
            and merged[-1]
            and not is_structural
            and not merged[-1].startswith(("#", "|"))
            and not merged[-1].endswith(("。", "！", "？", "!", "?", ";", "；", ":", "："))
            and re.search(r"[\u4e00-\u9fff]$", merged[-1])
            and re.match(r"^[\u4e00-\u9fffA-Za-z0-9（(《「]", line)
        ):
            merged[-1] = f"{merged[-1]}{line}"
        else:
            merged.append(line)
    return "\n".join(merged)


def _is_numeric_table_dump(text: str) -> bool:
    """Detect flattened PDF numeric tables (>35% digits) to avoid bogus prose rules."""
    compact = re.sub(r"\s+", "", text)
    if len(compact) < 12:
        return False
    num_chars = sum(1 for ch in compact if ch.isdigit() or ch in ",.()%-—")
    # Also detect long table header dumps with repeated currency units ("百萬港元 百萬港元")
    if text.count("百萬港元") >= 2 or text.count("百萬美元") >= 2 or text.count("HK$m") >= 2:
        return True
    return (num_chars / len(compact)) > 0.35

_NOISE_SUBJECTS = frozenset(
    {
        "系统",
        "本系统",
        "文档",
        "本文档",
        "规则",
        "约束",
        "条件",
        "说明",
        "备注",
        "注意",
        "如下",
        "以下",
        "要求",
        "必须",
        "禁止",
        "如果",
        "当",
        "否则",
        "例如",
        "包括",
        "其中",
        "所有",
        "任何",
        "每笔",
        "每次",
        "单笔",
        "the",
        "this",
        "that",
        "when",
        "if",
        "all",
        "any",
        "must",
        "note",
    }
)
_IGNORE_KV_KEYS = frozenset(
    {
        "http",
        "https",
        "ftp",
        "mailto",
        "注意",
        "提示",
        "备注",
        "说明",
        "例如",
        "示例",
        "note",
        "tip",
    }
)
_GENERIC_HEADINGS = frozenset(
    {
        "背景",
        "目标",
        "背景与目标",
        "背景与动机",
        "概述",
        "简介",
        "引言",
        "前言",
        "摘要",
        "目录",
        "总结",
        "结语",
        "附录",
        "参考",
        "参考资料",
        "参考文献",
        "变更记录",
        "更新日志",
        "注意事项",
        "常见问题",
        "业务规则",
        "核心规则",
        "核心约束",
        "约束条件",
        "规则与约束",
        "系统交互",
        "状态流转",
        "overview",
        "introduction",
        "background",
        "goals",
        "summary",
        "conclusion",
        "references",
        "appendix",
        "changelog",
        "faq",
        "notes",
        "rules",
        "constraints",
    }
)


def _is_generic_heading(heading: str) -> bool:
    if _PAGE_HEADING_RE.match(heading.strip()):
        return True
    cleaned = re.sub(r"^(?:第?[一二三四五六七八九十\d]+[、.．)\s]+)", "", heading.strip())
    norm = normalize_entity_name(cleaned)
    return not norm or norm in _GENERIC_HEADINGS or any(
        token in norm for token in ("背景与目标", "业务规则", "约束条件", "状态流转", "注意事项")
    )


def _clean_phrase(text: str, max_len: int = 120) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip(" \t\r\n,，;；:：。！？*-•`\"'[]【】「」")
    return cleaned[:max_len].strip()


def _clean_entity_name(raw: str) -> str:
    cleaned = _clean_phrase(raw, max_len=28)
    for prefix in (
        "如果",
        "若",
        "当",
        "仅当",
        "一旦",
        "严禁",
        "禁止",
        "不得",
        "不可",
        "必须",
        "应当",
        "需要",
        "所有",
        "任何",
        "每个",
        "每笔",
        "则",
        "自动",
        "该",
        "本",
    ):
        if cleaned.startswith(prefix) and len(cleaned) > len(prefix) + 1:
            cleaned = cleaned[len(prefix) :].strip()
    for suffix in (
        "必须",
        "应当",
        "需要",
        "计划",
        "直接",
        "自动",
        "并",
        "时",
        "后",
        "中",
        "的",
        "将",
        "已",
        "会",
        "可",
        "被",
    ):
        if cleaned.endswith(suffix) and len(cleaned) > len(suffix) + 1:
            cleaned = cleaned[: -len(suffix)].strip()
    if any(verb in cleaned for verb in ("冻结", "自动", "触发", "完成")):
        return ""
    return cleaned


def _is_valid_entity_name(name: str) -> bool:
    if not name or len(name) < 2 or len(name) > 28:
        return False
    low = normalize_entity_name(name)
    if low in _NOISE_SUBJECTS or low.isdigit():
        return False
    return not any(ch in name for ch in ("。", "，", ",", ";", "；", "\n", "|"))


def infer_link_status(sentence: str) -> tuple[str, str]:
    """Infer explicit LinkStatus and optional trigger condition from an evidence sentence."""
    low = sentence.lower()
    if any(cue in low for cue in _DEPRECATED_CUES):
        return LinkStatus.DEPRECATED.value, ""
    if _has_prohibition(sentence):
        return LinkStatus.PROHIBITED.value, ""

    m_approval = re.search(r"((?:有待|須待|须待)[\u4e00-\u9fff]{2,14}批准)", sentence)
    if m_approval:
        return LinkStatus.CONDITIONAL.value, m_approval.group(1)

    if any(cue in low for cue in _PLANNED_CUES):
        return LinkStatus.PLANNED.value, ""

    m_zh = _ZH_COND_RULE_RE.search(sentence)
    if m_zh:
        return LinkStatus.CONDITIONAL.value, _clean_phrase(m_zh.group("cond"), 80)
    m_en = _EN_COND_RULE_RE.search(sentence)
    if m_en:
        return LinkStatus.CONDITIONAL.value, _clean_phrase(m_en.group("cond"), 80)

    if any(cue in low for cue in _REQUIRED_CUES):
        return LinkStatus.REQUIRED.value, ""
    return LinkStatus.ACTIVE.value, ""


def _split_entity_property(lhs: str, fallback_entity: str) -> tuple[str, str]:
    """Split a Chinese/English constraint LHS like '订单的单笔金额' into (entity, property)."""
    cleaned = _clean_phrase(lhs, max_len=40)
    for prefix in (
        "如果",
        "若",
        "当",
        "當",
        "仅当",
        "僅當",
        "所有",
        "每个",
        "每笔",
        "单次",
        "确保",
        "確保",
        "保证",
        "保證",
        "並必須將",
        "并必须将",
        "必須將",
        "必须将",
        "須將",
        "须将",
        "必須",
        "必须",
    ):
        if cleaned.startswith(prefix) and len(cleaned) > len(prefix) + 1:
            cleaned = cleaned[len(prefix) :].strip()
    for suffix in ("保持", "维持", "維持", "控制", "限制"):
        if cleaned.endswith(suffix) and len(cleaned) > len(suffix) + 1:
            cleaned = cleaned[: -len(suffix)].strip()
    if "的" in cleaned:
        left, _, right = cleaned.partition("的")
        ent = _clean_entity_name(left)
        prop = _clean_phrase(right, max_len=24)
        if _is_valid_entity_name(ent) and prop:
            return ent, prop
    if "." in cleaned:
        left, _, right = cleaned.partition(".")
        ent = _clean_entity_name(left)
        prop = _clean_phrase(right, max_len=24)
        if _is_valid_entity_name(ent) and prop:
            return ent, prop
    return fallback_entity, cleaned or "value"


def _classify_rule_type(text: str, modality: str) -> str:
    low = text.lower()
    if modality == "state_transition":
        return "state_transition"
    if any(k in low for k in ("权限", "角色", "访问", "直连", "鉴权", "rbac", "auth", "access")):
        return "access_policy"
    if any(
        k in low for k in ("延迟", "sla", "超时", "响应", "可用性", "latency", "timeout", "within")
    ):
        return "sla_rule"
    if any(
        k in low for k in ("校验", "格式", "唯一", "必填", "为空", "长度", "validate", "unique")
    ):
        return "validation_rule"
    if any(k in low for k in ("审批", "审核", "通知", "告警", "触发", "退款", "approve", "notify")):
        return "workflow_trigger"
    return "business_rule"


def _infer_entity_type(name: str) -> str:
    low = name.lower()
    if any(
        k in low
        for k in (
            "系统",
            "服务",
            "网关",
            "平台",
            "数据库",
            "引擎",
            "模块",
            "api",
            "service",
            "db",
            "gateway",
            "redis",
            "sqlite",
            "kafka",
        )
    ):
        return "Technology"
    if any(
        k in low
        for k in (
            "总监",
            "经理",
            "审批人",
            "负责人",
            "用户",
            "客户",
            "管理员",
            "工程师",
            "admin",
            "user",
            "manager",
        )
    ):
        return "Person"
    if any(k in low for k in ("团队", "部门", "公司", "组织", "委员会", "team", "org", "corp")):
        return "Organization"
    return "Concept"


class DocumentOntologyDissector:
    """Dissect any uploaded document into entity properties, link states, rules, and constraints."""

    def __init__(
        self,
        llm: LLMProvider | None = None,
        *,
        enable_llm_enrichment: bool = False,
    ) -> None:
        self.llm = llm
        self.enable_llm_enrichment = enable_llm_enrichment

    def dissect(
        self,
        document: Document,
        chunks: list[Chunk],
        base_entities: list[EntityInstance],
        base_links: list[RelationLink],
        *,
        use_llm: bool | None = None,
    ) -> ExtractionResult:
        """Enrich entities/links and extract stateful links, business rules, and constraints."""
        entities_by_norm: dict[str, EntityInstance] = {}
        entities_list: list[EntityInstance] = []

        for ent in base_entities:
            copied = ent.model_copy(deep=True)
            entities_list.append(copied)
            entities_by_norm[normalize_entity_name(copied.name)] = copied
            for alias in copied.aliases:
                norm_a = normalize_entity_name(alias)
                if norm_a and norm_a not in entities_by_norm:
                    entities_by_norm[norm_a] = copied

        def ensure_entity(
            raw_name: str,
            *,
            entity_type: str | None = None,
            properties: dict[str, Any] | None = None,
            chunk_id: str | None = None,
        ) -> EntityInstance | None:
            cleaned = _clean_entity_name(raw_name)
            if not _is_valid_entity_name(cleaned):
                return None
            norm = normalize_entity_name(cleaned)
            existing = entities_by_norm.get(norm)
            if existing is not None:
                if properties:
                    existing.properties = merge_properties(existing.properties, properties)
                if chunk_id and chunk_id not in existing.source_chunk_ids:
                    existing.source_chunk_ids.append(chunk_id)
                return existing
            ent = EntityInstance(
                id=str(uuid.uuid4()),
                name=cleaned,
                entity_type=entity_type or _infer_entity_type(cleaned),
                properties=dict(properties or {}),
                source_doc_ids=[document.id],
                source_chunk_ids=[chunk_id] if chunk_id else [],
            )
            entities_list.append(ent)
            entities_by_norm[norm] = ent
            return ent

        # Lazily resolve/create primary document anchor only when properties attach to it
        doc_anchor: EntityInstance | None = entities_by_norm.get(
            normalize_entity_name(document.title)
        )
        default_entity_name = doc_anchor.name if doc_anchor else document.title

        def get_or_create_doc_anchor() -> EntityInstance | None:
            nonlocal doc_anchor
            if doc_anchor is None:
                doc_anchor = ensure_entity(
                    document.title,
                    entity_type="Document",
                    properties={"format": document.format.value},
                )
            return doc_anchor

        links_by_sig: dict[tuple[str, str, str], RelationLink] = {}
        chunk_text_by_id = {c.id: c.content for c in chunks}
        for lk in base_links:
            copied = lk.model_copy(deep=True)
            if (
                copied.evidence_chunk_id
                and copied.status == LinkStatus.ACTIVE.value
                and copied.relation_type not in {"MENTIONS", "AUTHORED_BY"}
            ):
                ev_text = chunk_text_by_id.get(copied.evidence_chunk_id, "")
                if ev_text:
                    inferred_st, inferred_cond = infer_link_status(ev_text[:400])
                    if inferred_st != LinkStatus.ACTIVE.value:
                        copied.status = inferred_st
                        copied.condition = copied.condition or inferred_cond
            links_by_sig[
                (copied.source_entity_id, copied.relation_type, copied.target_entity_id)
            ] = copied

        def add_stateful_link(
            src_ent: EntityInstance,
            rel: str,
            tgt_ent: EntityInstance,
            *,
            status: str,
            condition: str = "",
            excerpt: str = "",
            chunk_id: str | None = None,
            weight: float = 0.9,
        ) -> None:
            if src_ent.id == tgt_ent.id:
                return
            sig = (src_ent.id, rel, tgt_ent.id)
            props: dict[str, Any] = {"link_status": status}
            if condition:
                props["condition"] = condition
            if sig in links_by_sig:
                prev = links_by_sig[sig]
                if status != LinkStatus.ACTIVE.value:
                    prev.status = status
                if condition and not prev.condition:
                    prev.condition = condition
                if excerpt and not prev.evidence_excerpt:
                    prev.evidence_excerpt = excerpt
                prev.properties = merge_properties(prev.properties, props)
                return
            links_by_sig[sig] = RelationLink(
                id=str(uuid.uuid4()),
                source_entity_id=src_ent.id,
                relation_type=rel,
                target_entity_id=tgt_ent.id,
                status=status,
                condition=condition,
                evidence_excerpt=excerpt,
                properties=props,
                weight=weight,
                evidence_chunk_id=chunk_id,
            )

        rules: list[OntologyRule] = []
        seen_rule_keys: set[str] = set()
        constraints: list[OntologyConstraint] = []
        seen_cons_keys: set[str] = set()

        def register_rule(rule: OntologyRule) -> None:
            key = normalize_entity_name(f"{rule.condition}|{rule.action}")[:120]
            if not key or key in seen_rule_keys:
                return
            seen_rule_keys.add(key)
            rules.append(rule)

        def register_constraint(cons: OntologyConstraint) -> None:
            key = normalize_entity_name(
                f"{cons.target_entity}|{cons.target_property}|{cons.operator}|{cons.value}"
            )[:120]
            if not key or key in seen_cons_keys:
                return
            seen_cons_keys.add(key)
            constraints.append(cons)

        # Resolve primary reporting entity if defined in filing prose or Pillar 3 headers
        reporting_entity: EntityInstance | None = None
        for chunk in chunks[:10]:
            norm_head = _normalize_chunk_text(chunk.content)
            m_rep = _REPORTING_ENTITY_RE.search(norm_head) or _REPORTING_ENTITY_ALT_RE.search(
                norm_head
            )
            if m_rep:
                reporting_entity = ensure_entity(
                    m_rep.group(1),
                    entity_type="Organization",
                    chunk_id=chunk.id,
                )
                if reporting_entity is not None:
                    default_entity_name = reporting_entity.name
                    break

        # Scan every chunk deterministically
        for chunk in chunks:
            cleaned_chunk = _normalize_chunk_text(_CODE_FENCE_RE.sub("", chunk.content))
            raw_heading = (
                chunk.metadata.heading_path[-1] if chunk.metadata.heading_path else ""
            )
            active_heading = (
                raw_heading if (raw_heading and not _is_generic_heading(raw_heading)) else ""
            )
            active_entity: EntityInstance | None = (
                entities_by_norm.get(normalize_entity_name(active_heading))
                if active_heading
                else reporting_entity
            )

            def resolve_property_target(
                heading: str,
                cid: str,
            ) -> EntityInstance | None:
                nonlocal active_entity
                if active_entity is not None:
                    return active_entity
                if heading:
                    ent = ensure_entity(heading, chunk_id=cid)
                    if ent is not None:
                        active_entity = ent
                        return ent
                if reporting_entity is not None:
                    return reporting_entity
                return get_or_create_doc_anchor()

            # Pass 1: Line-level headings, 【entity】, KPI bullets, PDF tables, and Key: Value
            lines = cleaned_chunk.splitlines()
            table_headers: list[str] = []
            for raw_line in lines:
                line = raw_line.strip()
                if not line:
                    table_headers = []
                    continue

                m_head = _HEADING_RE.match(line)
                if m_head:
                    head_txt = m_head.group(1).strip()
                    if head_txt and not _is_generic_heading(head_txt):
                        active_heading = head_txt
                        active_entity = entities_by_norm.get(normalize_entity_name(head_txt))
                    else:
                        active_heading = ""
                        active_entity = reporting_entity
                    table_headers = []
                    continue

                # Bracketed entity marker at start of line, e.g. "【订单服务】"
                if line.startswith(("【", "「")) and len(line) <= 32:
                    m_br = _BRACKET_ENTITY_RE.search(line)
                    if m_br:
                        cand = ensure_entity(m_br.group(1), chunk_id=chunk.id)
                        if cand is not None:
                            active_entity = cand
                            active_heading = cand.name
                        continue

                # Markdown table rows -> bind columns as entity properties
                if _MD_TABLE_SEP_RE.match(line):
                    continue
                m_tbl = _MD_TABLE_ROW_RE.match(line)
                if m_tbl:
                    cells = [_clean_phrase(c, 60) for c in m_tbl.group(1).split("|")]
                    if not table_headers:
                        table_headers = cells
                    elif len(cells) >= 2 and cells[0]:
                        row_key = cells[0]
                        row_val = " | ".join(c for c in cells[1:] if c)
                        target = (
                            resolve_property_target(active_heading, chunk.id)
                            if row_val
                            else None
                        )
                        if target is not None and row_val:
                            target.properties = merge_properties(
                                target.properties, {row_key: row_val}
                            )
                    continue
                table_headers = []

                # Flattened PDF regulatory/financial percentage ratio table rows (e.g. KM1/LR2)
                for m_pct_row in _PDF_PCT_TABLE_ROW_RE.finditer(line):
                    lbl = _clean_phrase(m_pct_row.group("label"), 36)
                    val_s = m_pct_row.group("val").strip()
                    target = resolve_property_target(active_heading, chunk.id)
                    if target is not None and lbl and "下限前" not in lbl:
                        m_min_row = re.match(r"^最低(.+?)(?:規定|规定|要求)$", lbl)
                        if m_min_row:
                            metric_name = _clean_phrase(m_min_row.group(1), 24)
                            register_constraint(
                                OntologyConstraint(
                                    id=str(uuid.uuid4()),
                                    document_id=document.id,
                                    name=f"{target.name}.{metric_name} >= {val_s}%",
                                    constraint_type="threshold",
                                    target_entity=target.name,
                                    target_property=metric_name,
                                    operator=">=",
                                    value=f"{val_s}%",
                                    expression=f"{target.name}.{metric_name} >= {val_s}%",
                                    severity="hard",
                                    status="active",
                                    evidence_chunk_id=chunk.id,
                                    evidence_excerpt=m_pct_row.group(0)[:220],
                                    confidence=0.92,
                                )
                            )
                        else:
                            target.properties = merge_properties(
                                target.properties, {lbl: f"{val_s}%"}
                            )
                            if "總CET1緩衝要求" in lbl or "总CET1缓冲要求" in lbl:
                                total_cet1_req = round(4.5 + float(val_s), 2)
                                register_constraint(
                                    OntologyConstraint(
                                        id=str(uuid.uuid4()),
                                        document_id=document.id,
                                        name=f"{target.name}.CET1比率 >= {total_cet1_req}%",
                                        constraint_type="threshold",
                                        target_entity=target.name,
                                        target_property="CET1比率",
                                        operator=">=",
                                        value=f"{total_cet1_req}%",
                                        expression=(
                                            f"{target.name}.CET1比率 >= {total_cet1_req}% "
                                            f"(4.5% Basel III + {val_s}% 總CET1緩衝)"
                                        ),
                                        severity="hard",
                                        status="active",
                                        evidence_chunk_id=chunk.id,
                                        evidence_excerpt=m_pct_row.group(0)[:220],
                                        confidence=0.92,
                                    )
                                )

                # Pillar 1 8% minimum total capital footnote
                m_p1 = _PILLAR1_MIN_CAP_RE.search(line)
                if m_p1:
                    target = resolve_property_target(active_heading, chunk.id)
                    ent_nm = target.name if target is not None else default_entity_name
                    pct_s = m_p1.group("pct").strip()
                    register_constraint(
                        OntologyConstraint(
                            id=str(uuid.uuid4()),
                            document_id=document.id,
                            name=f"{ent_nm}.總資本比率 >= {pct_s}%",
                            constraint_type="threshold",
                            target_entity=ent_nm,
                            target_property="總資本比率",
                            operator=">=",
                            value=f"{pct_s}%",
                            expression=f"{ent_nm}.總資本比率 >= {pct_s}% (第一支柱最低資本規定)",
                            severity="hard",
                            status="active",
                            evidence_chunk_id=chunk.id,
                            evidence_excerpt=line[:220],
                            confidence=0.9,
                        )
                    )

                # Financial / operational KPI bullets (e.g. "– 除稅前利潤上升40%至993.53億港元")
                if line.startswith(("–", "—", "-", "*", "•")):
                    kpi_clauses = [c.strip() for c in re.split(r"[，,。]", line) if c.strip()]
                    for idx_c, kclause in enumerate(kpi_clauses):
                        probe = kclause if idx_c == 0 else f"– {kclause}"
                        m_kpi = _ZH_KPI_BULLET_RE.match(probe)
                        if m_kpi:
                            metric = _clean_phrase(m_kpi.group("metric"), 28)
                            val = m_kpi.group("val").strip()
                            delta = (m_kpi.group("delta") or "").strip()
                            prior = (m_kpi.group("prior") or "").strip()
                            formatted = val
                            if delta:
                                formatted = f"{val} ({delta})"
                            if prior:
                                formatted = f"{formatted} [{prior}]"
                            target = resolve_property_target(active_heading, chunk.id)
                            if target is not None and metric and len(metric) >= 2:
                                target.properties = merge_properties(
                                    target.properties, {metric: formatted}
                                )

                # Key: Value property lines (e.g. "- 负责人：张明" / "SLA: 99.95%")
                m_kv = _KV_LINE_RE.match(line)
                if m_kv:
                    k_raw = _clean_phrase(m_kv.group(1), 28)
                    v_raw = _clean_phrase(m_kv.group(2), 100)
                    if (
                        k_raw
                        and v_raw
                        and normalize_entity_name(k_raw) not in _IGNORE_KV_KEYS
                        and not v_raw.startswith("//")
                    ):
                        target = resolve_property_target(active_heading, chunk.id)
                        if target is not None:
                            target.properties = merge_properties(
                                target.properties, {k_raw: v_raw}
                            )

            # Pass 2: Sentence-level inline properties, stateful links, rules, and constraints
            sentences = [
                _clean_phrase(s, 320)
                for s in _SENTENCE_SPLIT_RE.split(cleaned_chunk)
                if len(s.strip()) >= 6
            ]
            for sent in sentences:
                if _is_numeric_table_dump(sent):
                    continue

                # 2a. Bracketed entities inside prose
                mentioned_in_sent: list[str] = []
                for m_br in _BRACKET_ENTITY_RE.finditer(sent):
                    e = ensure_entity(m_br.group(1), chunk_id=chunk.id)
                    if e is not None and e.name not in mentioned_in_sent:
                        mentioned_in_sent.append(e.name)

                # 2b. Inline Chinese "X的Y为Z" property extraction
                for m_prop in _INLINE_ZH_PROP_RE.finditer(sent):
                    e_name, p_name, p_val = m_prop.group(1), m_prop.group(2), m_prop.group(3)
                    ent_obj = ensure_entity(
                        e_name, properties={p_name: _clean_phrase(p_val, 40)}, chunk_id=chunk.id
                    )
                    if ent_obj is not None and ent_obj.name not in mentioned_in_sent:
                        mentioned_in_sent.append(ent_obj.name)

                # Track already-known entity names appearing in this sentence
                sent_low = sent.lower()
                for norm_name, ent_obj in list(entities_by_norm.items()):
                    if (
                        len(norm_name) >= 2
                        and ent_obj.entity_type != "Document"
                        and norm_name in sent_low
                        and ent_obj.name not in mentioned_in_sent
                    ):
                        mentioned_in_sent.append(ent_obj.name)

                # 2c. Stateful directed links (technical + corporate/M&A/regulatory/standards)
                link_status, link_cond = infer_link_status(sent)
                for pat, rel_type in (*_ZH_LINK_PATTERNS, *_EN_LINK_PATTERNS):
                    for m_lk in pat.finditer(sent):
                        src_e = ensure_entity(m_lk.group("src"), chunk_id=chunk.id)
                        tgt_e = ensure_entity(m_lk.group("tgt"), chunk_id=chunk.id)
                        if src_e is not None and tgt_e is not None and src_e.id != tgt_e.id:
                            eff_status = (
                                LinkStatus.DEPRECATED.value
                                if rel_type == "REPLACED_BY"
                                else link_status
                            )
                            add_stateful_link(
                                src_e,
                                rel_type,
                                tgt_e,
                                status=eff_status,
                                condition=link_cond,
                                excerpt=sent[:200],
                                chunk_id=chunk.id,
                            )
                            for nm in (src_e.name, tgt_e.name):
                                if nm not in mentioned_in_sent:
                                    mentioned_in_sent.append(nm)

                # Corporate subsidiary ownership
                for m_sub in _ZH_SUBSIDIARY_RE.finditer(sent):
                    child_e = ensure_entity(
                        m_sub.group("child"), entity_type="Organization", chunk_id=chunk.id
                    )
                    parent_e = ensure_entity(
                        m_sub.group("parent"), entity_type="Organization", chunk_id=chunk.id
                    )
                    if child_e and parent_e:
                        add_stateful_link(
                            child_e,
                            "SUBSIDIARY_OF",
                            parent_e,
                            status=LinkStatus.ACTIVE.value,
                            excerpt=sent[:200],
                            chunk_id=chunk.id,
                        )

                # Asset/business disposals (M&A)
                for m_disp in _ZH_DISPOSAL_RE.finditer(sent):
                    asset_e = ensure_entity(
                        m_disp.group("asset"), entity_type="Organization", chunk_id=chunk.id
                    )
                    buyer_e = ensure_entity(
                        m_disp.group("buyer"), entity_type="Organization", chunk_id=chunk.id
                    )
                    if asset_e and buyer_e:
                        disp_status = (
                            LinkStatus.DEPRECATED.value
                            if "完成交易" in sent
                            else (
                                LinkStatus.CONDITIONAL.value
                                if ("批准" in sent or "有待" in sent or "須待" in sent)
                                else link_status
                            )
                        )
                        disp_cond = link_cond
                        if not disp_cond and disp_status == LinkStatus.CONDITIONAL.value:
                            disp_cond = "有待監管機構批准"
                        add_stateful_link(
                            asset_e,
                            "DISPOSED_TO",
                            buyer_e,
                            status=disp_status,
                            condition=disp_cond,
                            excerpt=sent[:200],
                            chunk_id=chunk.id,
                        )

                # Business integration into branch/entity
                for m_int in _ZH_INTEGRATE_RE.finditer(sent):
                    src_e = ensure_entity(
                        m_int.group("src"), entity_type="Organization", chunk_id=chunk.id
                    )
                    tgt_e = ensure_entity(
                        m_int.group("tgt"), entity_type="Organization", chunk_id=chunk.id
                    )
                    if src_e and tgt_e:
                        add_stateful_link(
                            src_e,
                            "INTEGRATED_INTO",
                            tgt_e,
                            status=(
                                LinkStatus.CONDITIONAL.value
                                if "批准" in sent
                                else LinkStatus.PLANNED.value
                            ),
                            condition=link_cond or ("有待監管機構批准" if "批准" in sent else ""),
                            excerpt=sent[:200],
                            chunk_id=chunk.id,
                        )

                # Accounting / regulatory standard replacements (e.g. "HKFRS 18 將取代 HKAS 1")
                for m_std in _ZH_STD_REPLACE_RE.finditer(sent):
                    new_std = ensure_entity(
                        m_std.group("new"), entity_type="Concept", chunk_id=chunk.id
                    )
                    old_std = ensure_entity(
                        m_std.group("old"), entity_type="Concept", chunk_id=chunk.id
                    )
                    if old_std and new_std:
                        is_future = any(k in sent for k in ("將", "将", "2027", "2028", "預期"))
                        add_stateful_link(
                            old_std,
                            "REPLACED_BY",
                            new_std,
                            status=(
                                LinkStatus.PLANNED.value
                                if is_future
                                else LinkStatus.DEPRECATED.value
                            ),
                            condition=link_cond,
                            excerpt=sent[:200],
                            chunk_id=chunk.id,
                        )

                # Regulatory / accounting governance links
                if reporting_entity is not None:
                    for m_gov in _ZH_GOVERNED_BY_RE.finditer(sent):
                        reg_e = ensure_entity(
                            m_gov.group("reg"), entity_type="Concept", chunk_id=chunk.id
                        )
                        if reg_e:
                            add_stateful_link(
                                reporting_entity,
                                "GOVERNED_BY",
                                reg_e,
                                status=LinkStatus.REQUIRED.value,
                                excerpt=sent[:200],
                                chunk_id=chunk.id,
                            )

                # 2d. State-transition rules + link
                has_state_transition = False
                for m_tr in (
                    *_ZH_STATE_TRANS_RE.finditer(sent),
                    *_EN_STATE_TRANS_RE.finditer(sent),
                ):
                    src_state = _clean_phrase(m_tr.group(1), 24)
                    dst_state = _clean_phrase(m_tr.group(2), 24)
                    if src_state and dst_state and src_state != dst_state:
                        has_state_transition = True
                        src_s_ent = ensure_entity(
                            src_state,
                            entity_type="Concept",
                            properties={"kind": "lifecycle_state"},
                            chunk_id=chunk.id,
                        )
                        dst_s_ent = ensure_entity(
                            dst_state,
                            entity_type="Concept",
                            properties={"kind": "lifecycle_state"},
                            chunk_id=chunk.id,
                        )
                        if src_s_ent and dst_s_ent:
                            add_stateful_link(
                                src_s_ent,
                                "TRANSITIONS_TO",
                                dst_s_ent,
                                status=link_status,
                                condition=link_cond,
                                excerpt=sent[:200],
                                chunk_id=chunk.id,
                            )
                        register_rule(
                            OntologyRule(
                                id=str(uuid.uuid4()),
                                document_id=document.id,
                                name=f"状态流转: {src_state} -> {dst_state}",
                                rule_type="state_transition",
                                modality="state_transition",
                                status=("conditional" if link_cond else "active"),
                                condition=link_cond,
                                action=f"{src_state} -> {dst_state}",
                                subject_entities=mentioned_in_sent[:5],
                                evidence_chunk_id=chunk.id,
                                evidence_excerpt=sent[:220],
                                confidence=0.88,
                            )
                        )

                # 2e. Conditional IF/WHEN-THEN & Deontic Rules
                if not has_state_transition:
                    self._extract_rules_from_sentence(
                        sent=sent,
                        document_id=document.id,
                        chunk_id=chunk.id,
                        subjects=mentioned_in_sent,
                        register_rule=register_rule,
                    )

                # 2f. Constraints (range, max/min/lt/gt, temporal, enum, unique, required, forbid)
                fallback_ent = (
                    mentioned_in_sent[0]
                    if mentioned_in_sent
                    else (
                        active_entity.name
                        if active_entity
                        else (active_heading or default_entity_name)
                    )
                )
                self._extract_constraints_from_sentence(
                    sent=sent,
                    document_id=document.id,
                    chunk_id=chunk.id,
                    fallback_entity=fallback_ent,
                    register_constraint=register_constraint,
                )

        # Optional LLM enrichment when explicitly enabled with a real LLMProvider
        should_use_llm = self.enable_llm_enrichment if use_llm is None else use_llm
        if (
            should_use_llm
            and self.llm is not None
            and not isinstance(self.llm, HeuristicLLMProvider)
        ):
            self._enrich_with_llm(
                document=document,
                chunks=chunks,
                ensure_entity=ensure_entity,
                add_stateful_link=add_stateful_link,
                register_rule=register_rule,
                register_constraint=register_constraint,
            )

        return ExtractionResult(
            entities=entities_list,
            links=list(links_by_sig.values()),
            rules=rules,
            constraints=constraints,
        )

    def _extract_rules_from_sentence(
        self,
        *,
        sent: str,
        document_id: str,
        chunk_id: str,
        subjects: list[str],
        register_rule: Any,
    ) -> None:
        low = sent.lower()
        rule_status = (
            "deprecated"
            if any(c in low for c in _DEPRECATED_CUES)
            else ("planned" if any(c in low for c in _PLANNED_CUES) else "active")
        )

        # Conditional rules first
        m_cond = _ZH_COND_RULE_RE.search(sent) or _EN_COND_RULE_RE.search(sent)
        if m_cond:
            cond = _clean_phrase(m_cond.group("cond"), 100)
            act = _clean_phrase(m_cond.group("act"), 140)
            if len(cond) >= 2 and len(act) >= 3:
                modality = (
                    "must_not"
                    if _has_prohibition(act)
                    else ("must" if any(c in act.lower() for c in _REQUIRED_CUES) else "if_then")
                )
                rtype = _classify_rule_type(sent, modality)
                register_rule(
                    OntologyRule(
                        id=str(uuid.uuid4()),
                        document_id=document_id,
                        name=f"IF {cond[:28]} -> {act[:32]}",
                        rule_type=rtype,
                        modality=modality,
                        status="conditional" if rule_status == "active" else rule_status,
                        condition=cond,
                        action=act,
                        subject_entities=subjects[:5],
                        evidence_chunk_id=chunk_id,
                        evidence_excerpt=sent[:220],
                        confidence=0.86,
                    )
                )
                return

        # Deontic rules (must / must_not / should / may)
        modality = ""
        if _has_prohibition(sent):
            modality = "must_not"
        elif any(c in low for c in _REQUIRED_CUES):
            modality = "must"
        elif any(c in low for c in _SHOULD_CUES):
            modality = "should"
        elif any(c in low for c in _MAY_CUES) and len(sent) >= 12:
            modality = "may"

        if modality:
            rtype = _classify_rule_type(sent, modality)
            register_rule(
                OntologyRule(
                    id=str(uuid.uuid4()),
                    document_id=document_id,
                    name=f"[{modality}] {sent[:42]}",
                    rule_type=rtype,
                    modality=modality,
                    status=rule_status,
                    condition="",
                    action=sent[:180],
                    subject_entities=subjects[:5],
                    evidence_chunk_id=chunk_id,
                    evidence_excerpt=sent[:220],
                    confidence=0.82 if modality in {"must", "must_not"} else 0.72,
                )
            )

    @staticmethod
    def _is_conditional_antecedent_clause(clause: str) -> bool:
        """Detect trigger/IF antecedent clauses (e.g. '当支付延迟超过 200ms 时')."""
        stripped = clause.strip()
        if not stripped:
            return False
        low = stripped.lower()
        # Keep clauses that explicitly assert a normative requirement/cap/floor
        normative_cues = (
            "不得",
            "不能",
            "严禁",
            "嚴禁",
            "禁止",
            "必须",
            "必須",
            "须",
            "須",
            "至少",
            "不少于",
            "不少於",
            "不低于",
            "不低於",
            "不超过",
            "不超過",
            "保持",
            "维持",
            "維持",
            "上限",
            "下限",
            "最低",
            "最高",
            "must",
            "shall",
            "should",
            "at least",
            "at most",
            "no more than",
            "no less than",
        )
        if any(cue in low for cue in normative_cues):
            return False
        cond_prefixes = (
            "当",
            "當",
            "若",
            "倘",
            "倘若",
            "如果",
            "一旦",
            "如",
            "假如",
            "凡",
            "只要",
            "when ",
            "if ",
            "whenever ",
            "once ",
            "in case ",
        )
        cond_suffixes = ("时", "時", "的情况下", "的情況下", "的情形下", "的话", "的話")
        starts_cond = any(low.startswith(p) for p in cond_prefixes)
        ends_cond = any(low.endswith(s) for s in cond_suffixes)
        return starts_cond or ends_cond

    def _extract_constraints_from_sentence(
        self,
        *,
        sent: str,
        document_id: str,
        chunk_id: str,
        fallback_entity: str,
        register_constraint: Any,
    ) -> None:
        low = sent.lower()
        c_status = (
            "deprecated"
            if any(c in low for c in _DEPRECATED_CUES)
            else ("conditional" if _has_conditional(sent) else "active")
        )
        severity = (
            "soft"
            if any(c in low for c in _SHOULD_CUES)
            else (
                "hard"
                if (any(c in low for c in _REQUIRED_CUES) or _has_prohibition(sent))
                else "hard"
            )
        )
        matched_numeric = False

        # Restricted cash / asset encumbrance constraints (e.g. "不可動用之金額為2,010.03億港元")
        for m_rc in _ZH_RESTRICTED_CASH_RE.finditer(sent):
            val = m_rc.group("val").strip()
            register_constraint(
                OntologyConstraint(
                    id=str(uuid.uuid4()),
                    document_id=document_id,
                    name=f"{fallback_entity}.restricted_cash = {val}",
                    constraint_type="restriction",
                    target_entity=fallback_entity,
                    target_property="restricted_cash",
                    operator="restricted",
                    value=val,
                    expression=f"RESTRICTED({fallback_entity}.cash = {val})",
                    severity="hard",
                    status=c_status,
                    evidence_chunk_id=chunk_id,
                    evidence_excerpt=sent[:220],
                    confidence=0.9,
                )
            )
            matched_numeric = True

        # Evaluate comma-separated clauses independently so range + threshold in one sentence
        # are BOTH captured cleanly without masking each other.
        clauses = [c.strip() for c in re.split(r"[，,]", sent) if len(c.strip()) >= 4] or [sent]
        for clause in clauses:
            if self._is_conditional_antecedent_clause(clause):
                continue
            clause_has_range = False
            for m in _RANGE_RE.finditer(clause):
                ent, prop = _split_entity_property(m.group("lhs"), fallback_entity)
                val = f"{m.group('lo')} ~ {m.group('hi').strip()}"
                register_constraint(
                    OntologyConstraint(
                        id=str(uuid.uuid4()),
                        document_id=document_id,
                        name=f"{ent}.{prop} in [{val}]",
                        constraint_type="range",
                        target_entity=ent,
                        target_property=prop,
                        operator="between",
                        value=val,
                        expression=f"{ent}.{prop} BETWEEN {val}",
                        severity=severity,
                        status=c_status,
                        evidence_chunk_id=chunk_id,
                        evidence_excerpt=sent[:220],
                        confidence=0.88,
                    )
                )
                clause_has_range = True
                matched_numeric = True

            if not clause_has_range:
                clause_matched_threshold = False
                for pat, op in (
                    (_MAX_RE, "<="),
                    (_MIN_RE, ">="),
                    (_LT_RE, "<"),
                    (_GT_RE, ">"),
                ):
                    for m in pat.finditer(clause):
                        ent, prop = _split_entity_property(m.group("lhs"), fallback_entity)
                        val = m.group("val").strip()
                        register_constraint(
                            OntologyConstraint(
                                id=str(uuid.uuid4()),
                                document_id=document_id,
                                name=f"{ent}.{prop} {op} {val}",
                                constraint_type="threshold",
                                target_entity=ent,
                                target_property=prop,
                                operator=op,
                                value=val,
                                expression=f"{ent}.{prop} {op} {val}",
                                severity=severity,
                                status=c_status,
                                evidence_chunk_id=chunk_id,
                                evidence_excerpt=sent[:220],
                                confidence=0.87,
                            )
                        )
                        clause_matched_threshold = True
                        matched_numeric = True
                    if clause_matched_threshold:
                        break

        # 3. Temporal / SLA / TTL
        for m in _TEMPORAL_RE.finditer(sent):
            val = m.group("val").strip()
            register_constraint(
                OntologyConstraint(
                    id=str(uuid.uuid4()),
                    document_id=document_id,
                    name=f"{fallback_entity} within {val}",
                    constraint_type="temporal",
                    target_entity=fallback_entity,
                    target_property="duration",
                    operator="within",
                    value=val,
                    expression=f"{fallback_entity}.duration <= {val}",
                    severity=severity,
                    status=c_status,
                    evidence_chunk_id=chunk_id,
                    evidence_excerpt=sent[:220],
                    confidence=0.85,
                )
            )

        # 4. Enum / Allowed values
        for m in _ENUM_RE.finditer(sent):
            ent, prop = _split_entity_property(m.group("lhs"), fallback_entity)
            vals = _clean_phrase(m.group("vals"), 80)
            register_constraint(
                OntologyConstraint(
                    id=str(uuid.uuid4()),
                    document_id=document_id,
                    name=f"{ent}.{prop} IN ({vals[:32]})",
                    constraint_type="enum",
                    target_entity=ent,
                    target_property=prop,
                    operator="in",
                    value=vals,
                    expression=f"{ent}.{prop} IN [{vals}]",
                    severity="hard",
                    status=c_status,
                    evidence_chunk_id=chunk_id,
                    evidence_excerpt=sent[:220],
                    confidence=0.86,
                )
            )

        # 5. Uniqueness
        for m in _UNIQUE_RE.finditer(sent):
            ent, prop = _split_entity_property(m.group("lhs"), fallback_entity)
            register_constraint(
                OntologyConstraint(
                    id=str(uuid.uuid4()),
                    document_id=document_id,
                    name=f"UNIQUE({ent}.{prop})",
                    constraint_type="uniqueness",
                    target_entity=ent,
                    target_property=prop,
                    operator="unique",
                    value="true",
                    expression=f"UNIQUE({ent}.{prop})",
                    severity="hard",
                    status=c_status,
                    evidence_chunk_id=chunk_id,
                    evidence_excerpt=sent[:220],
                    confidence=0.88,
                )
            )

        # 6. Required / Non-null
        for m in _REQUIRED_RE.finditer(sent):
            ent, prop = _split_entity_property(m.group("lhs"), fallback_entity)
            register_constraint(
                OntologyConstraint(
                    id=str(uuid.uuid4()),
                    document_id=document_id,
                    name=f"REQUIRED({ent}.{prop})",
                    constraint_type="required",
                    target_entity=ent,
                    target_property=prop,
                    operator="required",
                    value="non-empty",
                    expression=f"NOT_NULL({ent}.{prop})",
                    severity="hard",
                    status=c_status,
                    evidence_chunk_id=chunk_id,
                    evidence_excerpt=sent[:220],
                    confidence=0.86,
                )
            )

        # 7. Hard Prohibitions (when not already captured as a numeric threshold)
        if not matched_numeric and _has_prohibition(sent):
            register_constraint(
                OntologyConstraint(
                    id=str(uuid.uuid4()),
                    document_id=document_id,
                    name=f"FORBIDDEN: {sent[:40]}",
                    constraint_type="prohibition",
                    target_entity=fallback_entity,
                    target_property="policy",
                    operator="forbidden",
                    value=sent[:140],
                    expression=f"FORBIDDEN({sent[:120]})",
                    severity="hard",
                    status=c_status,
                    evidence_chunk_id=chunk_id,
                    evidence_excerpt=sent[:220],
                    confidence=0.84,
                )
            )

    def _enrich_with_llm(
        self,
        *,
        document: Document,
        chunks: list[Chunk],
        ensure_entity: Any,
        add_stateful_link: Any,
        register_rule: Any,
        register_constraint: Any,
    ) -> None:
        """Optional structured LLM pass for nuanced implicit rules, constraints, and link states."""
        if self.llm is None or not chunks:
            return
        excerpt = "\n\n".join(c.content for c in chunks[:4])[:5500]
        system_prompt = (
            "You are an Ontology Dissection Analyst. Extract structured JSON from the document "
            "with keys: entity_properties (list of {entity, type, properties}), "
            "link_states (list of {source, relation, target, status, condition, evidence}), "
            "rules (list of {name, rule_type, modality, status, condition, action, subjects, "
            "evidence}), constraints (list of {name, constraint_type, target_entity, "
            "target_property, operator, value, expression, severity, status, evidence}). "
            "Allowed link status: active, required, conditional, prohibited, deprecated, planned."
        )
        try:
            payload = self.llm.complete_json(
                f"Document: {document.title}\n\n{excerpt}",
                system=system_prompt,
            )
        except Exception as exc:
            logger.debug("Optional LLM dissection enrichment skipped: %s", exc)
            return

        if not isinstance(payload, dict):
            return
        first_chunk_id = chunks[0].id
        for ep in payload.get("entity_properties", []) or []:
            if isinstance(ep, dict) and ep.get("entity"):
                ensure_entity(
                    str(ep["entity"]),
                    entity_type=str(ep.get("type") or "") or None,
                    properties=ep.get("properties")
                    if isinstance(ep.get("properties"), dict)
                    else {},
                    chunk_id=first_chunk_id,
                )
        for ls in payload.get("link_states", []) or []:
            if not isinstance(ls, dict):
                continue
            src_e = ensure_entity(str(ls.get("source", "")), chunk_id=first_chunk_id)
            tgt_e = ensure_entity(str(ls.get("target", "")), chunk_id=first_chunk_id)
            if src_e and tgt_e:
                add_stateful_link(
                    src_e,
                    str(ls.get("relation", "RELATES_TO")).strip().upper() or "RELATES_TO",
                    tgt_e,
                    status=str(ls.get("status", "active")).strip().lower() or "active",
                    condition=str(ls.get("condition", "")).strip(),
                    excerpt=str(ls.get("evidence", ""))[:200],
                    chunk_id=first_chunk_id,
                )
        for r in payload.get("rules", []) or []:
            if not isinstance(r, dict) or not (r.get("action") or r.get("name")):
                continue
            register_rule(
                OntologyRule(
                    id=str(uuid.uuid4()),
                    document_id=document.id,
                    name=str(r.get("name") or r.get("action"))[:64],
                    rule_type=str(r.get("rule_type") or "business_rule"),
                    modality=str(r.get("modality") or "must"),
                    status=str(r.get("status") or "active"),
                    condition=str(r.get("condition") or ""),
                    action=str(r.get("action") or ""),
                    subject_entities=[str(x) for x in (r.get("subjects") or []) if x],
                    evidence_chunk_id=first_chunk_id,
                    evidence_excerpt=str(r.get("evidence") or "")[:220],
                    confidence=0.9,
                )
            )
        for c in payload.get("constraints", []) or []:
            if not isinstance(c, dict) or not (c.get("expression") or c.get("name")):
                continue
            register_constraint(
                OntologyConstraint(
                    id=str(uuid.uuid4()),
                    document_id=document.id,
                    name=str(c.get("name") or c.get("expression"))[:64],
                    constraint_type=str(c.get("constraint_type") or "threshold"),
                    target_entity=str(c.get("target_entity") or ""),
                    target_property=str(c.get("target_property") or ""),
                    operator=str(c.get("operator") or ""),
                    value=str(c.get("value") or ""),
                    expression=str(c.get("expression") or ""),
                    severity=str(c.get("severity") or "hard"),
                    status=str(c.get("status") or "active"),
                    evidence_chunk_id=first_chunk_id,
                    evidence_excerpt=str(c.get("evidence") or "")[:220],
                    confidence=0.9,
                )
            )
