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
    DocumentDissection,
    EntityInstance,
    ExtractionResult,
    LinkStatus,
    OntologyConstraint,
    OntologyRule,
    RelationLink,
)
from doc_tor.ontology.extractor import _clean_heading_entity_name, merge_properties
from doc_tor.storage.graph import normalize_entity_name

logger = logging.getLogger(__name__)

_SENTENCE_SPLIT_RE = re.compile(
    r"[。！？!?;\n]+|(?<!\d)\.(?!\d)\s+(?=[A-Z0-9\[【「])"
)
_CODE_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_HEADING_RE = re.compile(r"^\s*#{1,6}\s+(.+?)\s*$")
_PAGE_HEADING_RE = re.compile(r"^(?:page\s+\d+|第\s*\d+\s*[页頁]|p\.\s*\d+)$", re.IGNORECASE)
_BRACKET_ENTITY_RE = re.compile(r"[【「《]([^】」》]{2,32})[】」》]")
_KV_LINE_RE = re.compile(
    r"^\s*(?:[-*+•]|\d+[.)、])?\s*"
    r"(?:\*\*)?([A-Za-z\u4e00-\u9fff][A-Za-z0-9_\-\u4e00-\u9fff\s/]{0,24}?)(?:\*\*)?"
    r"\s*[:：]\s*(.+?)\s*$"
)
_MD_TABLE_ROW_RE = re.compile(r"^\s*\|(.+)\|\s*$")
_MD_TABLE_SEP_RE = re.compile(r"^\s*\|[\s:\-|]+\|\s*$")

# Reporting entity definition in financial/legal filings: "本文件包括<Entity>（「本行」）..."
_REPORTING_ENTITY_RE = re.compile(
    r"(?:(?:本文件包括|本報告涵蓋|本报告涵盖|本披露涵蓋|本披露涵盖|本報表涵蓋|本报表涵盖)\s*)?"
    r"([\u4e00-\u9fffA-Za-z0-9（）()]{3,30}(?:有限公司|股份有限公司|集團|集团|銀行|银行))"
    r"\s*[（(]\s*[「『\"']?(?:本行|本公司|本集團|本集团|本機構|本机构)[」』\"']?\s*[）)]"
)
_REPORTING_ENTITY_ALT_RE = re.compile(
    r"(?:(?:本行|本公司)\s+|(?<=^)|(?<=\n))"
    r"([\u4e00-\u9fff]{3,24}(?:有限公司|股份有限公司))"
    r"(?:\s+於\d{4}年|\s*20\d{2}年|\s|$)"
)
_EN_REPORTING_ENTITY_RE = re.compile(
    r"\b(?:this\s+(?:document|report|disclosure)\s+(?:comprises|covers)\s+.*?\bof\s+)?"
    r"(The\s+Hongkong\s+and\s+Shanghai\s+Banking\s+Corporation\s+Limited|"
    r"[A-Z][A-Za-z0-9&,\- ]{3,48}\s+"
    r"(?:Banking\s+Corporation\s+Limited|Bank\s+Limited|Holdings\s+plc))"
    r"(?:\s*\(\s*['\"\u2018\u201c]?(?:the\s+Bank|the\s+Group|the\s+Company|HBAP))?",
    re.IGNORECASE,
)

# Flattened PDF regulatory/financial percentage ratio table rows (works inline after chunking):
# e.g. "5 & 5a CET1比率(%) 17.0" / "17 流動性覆蓋比率(%) 135.9" / "26 最低槓桿比率規定(%) 3.0"
_PDF_PCT_TABLE_ROW_RE = re.compile(
    r"(?<![A-Za-z\u4e00-\u9fff])"
    r"(?P<label>(?:[A-Z]{2,6}\d?|[\u4e00-\u9fff])[\u4e00-\u9fffA-Za-z0-9()（）「」\-]{1,26}?)\s*"
    r"\(\s*%\s*\)\s*(?:\d\s+)?(?P<val>\d+(?:\.\d+)?)"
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
            r"(?P<src>[\u4e00-\u9fffA-Za-z0-9_\-]{2,28}?)\s*"
            r"(?:必须|应当|需要|需)?(?:由|经由|通过)\s*"
            r"(?P<tgt>[\u4e00-\u9fffA-Za-z0-9_\-]{2,28}?)\s*"
            r"(?:审批|审核|校验|风控|批准)"
        ),
        "APPROVED_BY",
    ),
    (
        re.compile(
            r"(?P<src>[\u4e00-\u9fffA-Za-z0-9_\-]{2,28}?)\s*"
            r"(?:(?:已|已经)?(?:废弃|下线|停用|淘汰)[，,]\s*)?"
            r"(?:已|已经)?被\s*(?P<tgt>[\u4e00-\u9fffA-Za-z0-9_\-]{2,28}?)\s*(?:替代|替换|取代)"
        ),
        "REPLACED_BY",
    ),
    (
        re.compile(
            r"(?:严禁|禁止|不得|不可|不允许)?\s*"
            r"(?P<src>[\u4e00-\u9fffA-Za-z0-9_\-]{2,28}?)\s*"
            r"(?:严禁|禁止|不得|不可|不允许|必须|应当|需要|计划|待|不再|已停止)?\s*"
            r"(?:直接)?(?:访问|直连|连接|读写|查询)\s*"
            r"(?P<tgt>[\u4e00-\u9fffA-Za-z0-9_\-]{2,28})"
        ),
        "ACCESSES",
    ),
    (
        re.compile(
            r"(?P<src>[\u4e00-\u9fffA-Za-z0-9_\-]{2,28}?)\s*"
            r"(?:严禁|禁止|不得|必须|应当|强制|需要|计划|不再|已停止)?\s*"
            r"(?:依赖|强依赖|基于)\s*"
            r"(?P<tgt>[\u4e00-\u9fffA-Za-z0-9_\-]{2,28}?)\s*"
            r"(?=(?:完成|进行|实现|来|以|，|,|。|$))"
        ),
        "DEPENDS_ON",
    ),
    (
        re.compile(
            r"(?P<src>[\u4e00-\u9fffA-Za-z0-9_\-]{2,28}?)\s*"
            r"(?:严禁|禁止|不得|必须|应当|需要|计划|不再|已停止|通过|自动)?\s*"
            r"(?:调用|使用(?!价值|價值|者|进行|進行|寿命|壽命|权|權)|对接|触发)\s*"
            r"(?P<tgt>[\u4e00-\u9fffA-Za-z0-9_\-]{2,28}?)\s*"
            r"(?=(?:完成|进行|实现|来|以|（|\(|，|,|。|$))"
        ),
        "USES",
    ),
    (
        re.compile(
            r"(?P<src>[\u4e00-\u9fffA-Za-z0-9_\-]{2,28}?)\s*"
            r"(?:属于|归属于|隶属于)\s*"
            r"(?P<tgt>[\u4e00-\u9fffA-Za-z0-9_\-]{2,28})"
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
    r"(?:乃)?(?:按照|根據|根据|遵照|遵守|遵循|符合)\s*"
    r"(?:香港會計師公會頒布之|香港)?《?(?P<reg>(?:HKFRS|HKAS|IFRS|IAS)\s*\d+|GDPR|Basel\s*(?:III|II|IV)?|"
    r"[\u4e00-\u9fff（）()]{3,26}(?:條例|条例|規則|规则|準則|准则|法規|法规))》?",
    re.IGNORECASE,
)
_REFERENCED_FILING_RE = re.compile(
    r"(?:參閱|参阅|載於|载于|詳見|详见)\s*《?(?P<rep>20\d{2}\s*年"
    r"(?:年報(?:及賬目|及账目)?|年报(?:及账目)?|中期(?:財務)?報告|中期(?:财务)?报告|"
    r"年度(?:財務)?報告|年度(?:财务)?报告))》?"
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
    rf"至少(?:为|為|維持於|维持于|維持在|维持在|保持在|達到|达到)?|"
    rf"最少(?:達到|达到|為|为)?|最低(?:为|為)?|下限(?:为|為)?|"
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
            and not merged[-1].startswith(("#", "|", "-", "*", "•", "–", "—"))
            and not _KV_LINE_RE.match(merged[-1])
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
        "本服务",
        "本服務",
        "本行",
        "本公司",
        "本集团",
        "本集團",
        "本机构",
        "本機構",
        "集团",
        "集團",
        "公司",
        "银行",
        "銀行",
        "文档",
        "本文档",
        "本文件",
        "本报告",
        "本報告",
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
        "備註",
        "说明",
        "說明",
        "例如",
        "示例",
        "附註",
        "附注",
        "合计",
        "合計",
        "总计",
        "總計",
        "小计",
        "小計",
        "表",
        "表格",
        "note",
        "notes",
        "tip",
        "total",
        "subtotal",
        "table",
        "n/a",
        "na",
        "none",
        "null",
    }
)
_GENERIC_HEADINGS = frozenset(
    {
        "背景",
        "目标",
        "背景与目标",
        "背景与动机",
        "概述",
        "概覽",
        "概览",
        "简介",
        "引言",
        "前言",
        "摘要",
        "目录",
        "目錄",
        "总结",
        "结语",
        "附录",
        "附錄",
        "附註",
        "附注",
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
        "财务摘要",
        "財務摘要",
        "主要指标",
        "主要指標",
        "主要财务指标",
        "主要財務指標",
        "监管资本",
        "監管資本",
        "资本充足",
        "資本充足",
        "资本充足度",
        "資本充足度",
        "流动性",
        "流動性",
        "杠杆比率",
        "槓桿比率",
        "风险管理",
        "風險管理",
        "业绩摘要",
        "業績摘要",
        "集团摘要",
        "集團摘要",
        "overview",
        "introduction",
        "background",
        "goals",
        "summary",
        "executive summary",
        "conclusion",
        "references",
        "appendix",
        "changelog",
        "faq",
        "notes",
        "rules",
        "constraints",
        "key metrics",
        "financial highlights",
        "capital adequacy",
    }
)

_PILLAR3_TEMPLATE_HEADING_RE = re.compile(
    r"^(?:KM|OV|CC|CCR|LR|LIQ|CR|MR|IRRBB|SECA|TLAC|LAC|GSIB|CCyB)\d*[A-Za-z]?\s*[:：\-—\s]",
    re.IGNORECASE,
)
_TABLE_OR_NOTE_HEADING_RE = re.compile(
    r"^(?:表|表格|附註|附注|附錄|附录|圖表|图表|Table|Exhibit|Note|Appendix|Schedule|Section|Chapter|Part)\s*\d*\b",
    re.IGNORECASE,
)
_DOC_BANNER_ZH_SUFFIXES = (
    "規範",
    "规范",
    "協議",
    "协议",
    "報告",
    "报告",
    "披露",
    "手冊",
    "手册",
    "指南",
    "白皮書",
    "白皮书",
    "方案",
    "細則",
    "细则",
    "大綱",
    "大纲",
    "摘要",
    "總覽",
    "总览",
    "說明書",
    "说明书",
    "公告",
    "通告",
    "章程",
    "政策",
    "策略",
    "制度",
    "辦法",
    "办法",
    "路線圖",
    "路线图",
    "報表",
    "报表",
    "賬目",
    "账目",
)
_DOC_BANNER_EN_RE = re.compile(
    r"\b(?:specification|spec|policy|policies|agreement|report|disclosures?|manual|guide|"
    r"guidelines|handbook|whitepaper|overview|charter|roadmap|filing|statement|highlights)\s*$",
    re.IGNORECASE,
)
_DOC_BANNER_PERIOD_CUE_RE = re.compile(
    r"\b(?:live\s+doc|pillar\s*[123]|q[1-4]\s*20\d{2}|20\d{2}\s*q[1-4]|[1-4]q\s*20\d{2}|"
    r"h[12]\s*20\d{2}|20\d{2}\s*h[12]|20\d{2}\s+interim|interim\s+20\d{2}|fy\s*20\d{2})\b|"
    r"第三支柱|20\d{2}\s*年(?:第[一二三四1-4]季度|中期|年報|年报|年度)",
    re.IGNORECASE,
)

# Legitimate English 6-letter words composed solely of [a-f] so hex-hash filter won't drop them
_ENGLISH_HEX_WORDS = frozenset({"facade", "decade", "deface", "efface", "bedded", "beaded"})
_SYNTHETIC_KEY_RE = re.compile(
    r"^(?:prop|col|field|slot|attr|item|unnamed)(?:_\d+)?(?:_[0-9a-f]{4,})?$"
)
_HEX_HASH_SUFFIX_RE = re.compile(r"_([0-9a-f]{6})$")
_ROW_INDEX_KEY_RE = re.compile(
    r"^(?:\d+[a-z]?|\d+\s*(?:&|及|和|,|/|-)\s*\d+[a-z]?|"
    r"(?:eu|hk|uk|us)[-\s]?\d+[a-z]?|"
    r"(?:km|ov|cc|ccr|lr|liq|cr|mr|irrbb)\d+[a-z]?)$",
    re.IGNORECASE,
)
_FOOTNOTE_KEY_RE = re.compile(
    r"^(?:[\(\[（【]?\s*(?:\d+|[a-z]|[ivxlcdm]+|[一二三四五六七八九十])\s*[\)\]）】]\.?|"
    r"(?:附註|附注|註|注|註釋|注释|腳註|脚注|備註|备注|note|notes|footnote|ref)\s*\d*[a-z]?)$",
    re.IGNORECASE,
)
_PURE_UNIT_OR_CURRENCY_KEY_RE = re.compile(
    r"^(?:hk\$m?|us\$m?|rmb|cny|hkd|usd|eur|gbp|jpy|"
    r"百萬港元|百万港元|億港元|亿港元|萬港元|万港元|港元|"
    r"百萬美元|百万美元|億美元|亿美元|美元|"
    r"百萬元|百万元|億元|亿元|萬元|万元|人民幣|人民币|元|"
    r"bps|基點|基点|百分比|percentage)$",
    re.IGNORECASE,
)
_PURE_NUMERIC_VALUE_KEY_RE = re.compile(
    r"^[+-]?(?:hk\$|us\$|\$|¥|£|€)?\s*\d+(?:,\d+)*(?:\.\d+)?\s*"
    r"(?:%|‰|bps|ms|s|kb|mb|gb|tb|億港元|亿港元|百萬港元|百万港元|港元|美元|元|"
    r"年|個月|个月|天|小時|小时|分钟|分鐘|秒)?$",
    re.IGNORECASE,
)
_PURE_DATE_OR_PERIOD_KEY_RE = re.compile(
    r"^(?:(?:於|于|截至)?\s*20\d{2}\s*年(?:\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*日)?)?(?:止.*)?|"
    r"(?:as\s+(?:at|of)\s+)?\d{1,2}\s+[a-z]{3,9}\s+20\d{2}|"
    r"20\d{2}[-/]\d{1,2}[-/]\d{1,2}|"
    r"(?:q[1-4]|[1-4]q|h[12]|[12]h|fy)\s*20\d{2}|"
    r"20\d{2}\s*[-/\s]?(?:q[1-4]|h[12]|fy))$",
    re.IGNORECASE,
)
_TRAILING_FOOTNOTE_SUP_RE = re.compile(r"\s*[\(\[（]\s*(?:\d+|[a-z])\s*[\)\]）]$")


def _is_generic_heading(heading: str) -> bool:
    stripped = unicodedata.normalize("NFKC", heading or "").strip()
    if not stripped or _PAGE_HEADING_RE.match(stripped):
        return True
    if _PILLAR3_TEMPLATE_HEADING_RE.match(stripped) or _TABLE_OR_NOTE_HEADING_RE.match(stripped):
        return True
    cleaned = re.sub(r"^(?:第?[一二三四五六七八九十\d]+[、.．)\s]+)", "", stripped)
    norm = normalize_entity_name(cleaned)
    return not norm or norm in _GENERIC_HEADINGS or any(
        token in norm
        for token in (
            "背景与目标",
            "业务规则",
            "约束条件",
            "状态流转",
            "注意事项",
            "财务摘要",
            "財務摘要",
            "主要指标",
            "主要指標",
        )
    )


def _is_document_banner_heading(heading: str, document_title: str = "") -> bool:
    """Detect document-level title/spec/report banner headings that should not steal entity KPIs."""
    norm_h = unicodedata.normalize("NFKC", heading or "").strip()
    if not norm_h:
        return True
    if document_title and normalize_entity_name(norm_h) == normalize_entity_name(
        unicodedata.normalize("NFKC", document_title)
    ):
        return True
    if _DOC_BANNER_PERIOD_CUE_RE.search(norm_h):
        return True
    if any(norm_h.endswith(sfx) for sfx in _DOC_BANNER_ZH_SUFFIXES):
        return True
    return bool(_DOC_BANNER_EN_RE.search(norm_h))


def _clean_phrase(text: str, max_len: int = 120) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip(" \t\r\n,，;；:：。！？*-•`\"'[]【】「」")
    return cleaned[:max_len].strip()


def _clean_property_key(raw_key: str) -> str:
    """Normalize a candidate property key and strip trailing footnote superscripts."""
    norm = unicodedata.normalize("NFKC", raw_key or "")
    cleaned = _clean_phrase(norm, max_len=48)
    cleaned = _TRAILING_FOOTNOTE_SUP_RE.sub("", cleaned).strip()
    if cleaned.endswith("(%)"):
        cleaned = cleaned[:-3].strip()
    return cleaned


def _is_row_index_cell(cell: str) -> bool:
    """Return True if a Markdown table's first cell is a row number or template row code."""
    norm = unicodedata.normalize("NFKC", cell or "").strip().strip(".):")
    if not norm:
        return False
    return bool(_ROW_INDEX_KEY_RE.match(norm) or _FOOTNOTE_KEY_RE.match(norm))


def is_valid_property_key(raw_key: str) -> bool:
    """Validate that an extracted property key is a clean human/domain attribute name."""
    raw_norm = unicodedata.normalize("NFKC", raw_key or "").strip()
    if not raw_norm or _FOOTNOTE_KEY_RE.match(raw_norm):
        return False
    key = _clean_property_key(raw_norm)
    if not key or len(key) < 2:
        return False
    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in key)
    if (has_cjk and len(key) > 26) or (not has_cjk and len(key) > 40):
        return False
    if not any(ch.isalpha() or ("\u4e00" <= ch <= "\u9fff") for ch in key):
        return False

    low = normalize_entity_name(key)
    if low in _IGNORE_KV_KEYS:
        return False
    if _SYNTHETIC_KEY_RE.match(low):
        return False
    m_hex = _HEX_HASH_SUFFIX_RE.search(low)
    if m_hex and m_hex.group(1) not in _ENGLISH_HEX_WORDS:
        return False
    if (
        _ROW_INDEX_KEY_RE.match(low)
        or _FOOTNOTE_KEY_RE.match(low)
        or _PURE_UNIT_OR_CURRENCY_KEY_RE.match(low)
        or _PURE_NUMERIC_VALUE_KEY_RE.match(low)
        or _PURE_DATE_OR_PERIOD_KEY_RE.match(low)
    ):
        return False
    if any(ch in key for ch in ("。", "！", "？", ";", "；", "\n", "|", "=", "<", ">")):
        return False
    if key.count("(") != key.count(")"):
        return False
    if key.startswith(
        ("其中", "當中", "当中", "包括", "不包括", "減:", "減：", "加:", "加：", "减:", "减：")
    ) or low.startswith(("of which", "less:", "add:")):
        return False
    return not any(
        clause in key
        for clause in (
            "不包括",
            "但包括",
            "本文件",
            "本報告",
            "本报告",
            "不得",
            "嚴禁",
            "严禁",
            "必須",
            "必须",
            "如果",
            "倘若",
        )
    )


def _is_meaningful_property_value(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, (list, dict)):
        return bool(val)
    sval = unicodedata.normalize("NFKC", str(val)).strip()
    return bool(sval) and sval.lower() not in {"-", "—", "–", "n/a", "na", "null", "none"}


def _sanitize_properties(
    props: dict[str, Any] | None,
    *,
    preserve_doc_meta: bool = False,
) -> dict[str, Any]:
    """Filter out noisy PDF/table/hash property keys while preserving clean domain attributes."""
    if not isinstance(props, dict):
        return {}
    cleaned: dict[str, Any] = {}
    for raw_k, raw_v in props.items():
        if not isinstance(raw_k, str) or not _is_meaningful_property_value(raw_v):
            continue
        if preserve_doc_meta and raw_k in {"format", "author", "tags"}:
            cleaned[raw_k] = raw_v
            continue
        k = _clean_property_key(raw_k)
        if is_valid_property_key(k):
            cleaned[k] = raw_v
    return cleaned


def _clean_entity_name(raw: str) -> str:
    norm_raw = unicodedata.normalize("NFKC", raw or "")
    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in norm_raw)
    cleaned = _clean_phrase(norm_raw, max_len=32 if has_cjk else 64)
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
    if not name or len(name) < 2:
        return False
    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in name)
    if (has_cjk and len(name) > 32) or (not has_cjk and len(name) > 64):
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
    for suffix in (
        "保持",
        "维持",
        "維持",
        "控制",
        "限制",
        "必須",
        "必须",
        "應當",
        "应当",
        "須",
        "须",
        "應",
        "应",
    ):
        if cleaned.endswith(suffix) and len(cleaned) > len(suffix) + 1:
            cleaned = cleaned[: -len(suffix)].strip()
    if "的" in cleaned:
        left, _, right = cleaned.partition("的")
        ent = _clean_entity_name(left)
        prop = _clean_phrase(right, max_len=24)
        if _is_valid_entity_name(ent) and prop:
            return ent, prop
        if prop:
            return fallback_entity, prop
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


_FINANCIAL_REPORT_RE = re.compile(
    r"(?:^20\d{2}\s*年\s*(?:年報(?:及賬目|及账目)?|年报(?:及账目)?|年度(?:財務)?報告|年度(?:财务)?报告|"
    r"中期(?:財務)?報告|中期(?:财务)?报告|中期業績|第[一二三四1-4]季度.*?報告)$|"
    r"(?:年報及賬目|年报及账目|中期財務報告|中期财务报告|年度財務報告|年度财务报告)$|"
    r"^(?:annual\s+report(?:\s+and\s+accounts)?|interim\s+financial\s+report)\s*20\d{2}$|"
    r"^20\d{2}\s+(?:annual\s+report(?:\s+and\s+accounts)?|interim\s+financial\s+report)$)",
    re.IGNORECASE,
)
_REGULATION_CODE_RE = re.compile(
    r"^(?:hkfrs|hkas|ifrs|ias|gdpr|ccpa|hipaa|sox|pci[\-\s]?dss|basel\s*(?:iii|ii|iv|3|2|4)?|"
    r"pillar\s*[123]|iso(?:/iec)?\s*\d+|gb/t\s*[\d.\-]+|jr/t\s*[\d.\-]+|nist\s*[a-z0-9\-]*)"
    r"(?:\s*\d+(?:\.\d+)?)?$",
    re.IGNORECASE,
)
_NORMATIVE_STANDARD_CUES = (
    "国家",
    "國家",
    "行业",
    "行業",
    "国际",
    "國際",
    "监管",
    "監管",
    "技术规范",
    "技術規範",
    "安全规范",
    "安全規範",
    "合规规范",
    "合規規範",
    "保护规范",
    "保護規範",
    "披露规范",
    "披露規範",
    "会计",
    "會計",
)
_DATASTORE_EXACT_NAMES = frozenset(
    {
        "redis",
        "postgresql",
        "postgres",
        "sqlite",
        "mysql",
        "mariadb",
        "mongodb",
        "cassandra",
        "dynamodb",
        "elasticsearch",
        "opensearch",
        "clickhouse",
        "snowflake",
        "bigquery",
        "lancedb",
        "milvus",
        "qdrant",
        "rocksdb",
        "leveldb",
        "etcd",
    }
)
_DATASTORE_EN_RE = re.compile(
    r"(?:db|database|vault|cache|ledger|datastore|kvstore|vectorstore|objectstore|"
    r"eventstore|datawarehouse|lakehouse)$|ledger",
    re.IGNORECASE,
)
_SERVICE_EN_RE = re.compile(
    r"(?:gateway|service|services|engine|api|worker)$",
    re.IGNORECASE,
)
_ORG_EXACT_NAMES = frozenset(
    {
        "hkma",
        "金管局",
        "香港金融管理局",
        "金融管理局",
        "證監會",
        "证监会",
        "sfc",
        "sec",
        "fca",
        "pra",
        "mas",
        "pboc",
        "人民銀行",
        "人民银行",
        "香港會計師公會",
        "hkicpa",
        "iasb",
        "bis",
        "hsbc",
        "hbap",
    }
)
_ORG_EN_SUFFIX_RE = re.compile(
    r"\b(?:inc|corp|corporation|ltd|limited|plc|llc|llp|gmbh|holdings?|group|bank|bancorp|branch)\.?$",
    re.IGNORECASE,
)


def infer_fine_grained_entity_type(
    name: str,
    current_type: str = "Concept",
    context_text: str = "",
) -> str:
    """Deterministically promote generic Concept/Technology into fine-grained ObjectTypes."""
    norm_name = unicodedata.normalize("NFKC", name or "").strip()
    base_type = (current_type or "Concept").strip() or "Concept"
    if not norm_name or base_type not in {"Concept", "Technology"}:
        return base_type

    low = normalize_entity_name(norm_name)
    ctx_norm = unicodedata.normalize("NFKC", context_text or "")

    if base_type == "Concept":
        # 1. Referenced external filings / financial reports
        if _FINANCIAL_REPORT_RE.search(norm_name):
            return "FinancialReport"

        # 2. Ordinances, laws, accounting standards, Basel/Pillar 3, normative regulations
        if _REGULATION_CODE_RE.match(low) or norm_name in {
            "第三支柱",
            "巴塞爾協定",
            "巴塞尔协议",
            "巴塞爾協議III",
            "巴塞尔协议III",
            "香港財務報告準則",
            "国际财务报告准则",
            "國際財務報告準則",
        }:
            return "Regulation"
        if norm_name.endswith(
            ("條例", "条例", "準則", "准则", "法規", "法规", "法案", "法令", "公約", "公约")
        ):
            return "Regulation"
        if re.search(r"\b(?:ordinance|regulation|directive|statute)\b$", low):
            return "Regulation"
        reg_rule_cues = (
            "銀行",
            "银行",
            "上市",
            "金融",
            "資本",
            "资本",
            "流動性",
            "流动性",
            "披露",
            "處置",
            "处置",
            "監管",
            "监管",
            "會計",
            "会计",
        )
        if (
            norm_name.endswith(("規則", "规则"))
            and norm_name not in {"业务规则", "核心规则", "规则"}
            and (any(k in norm_name for k in reg_rule_cues) or f"《{norm_name}》" in ctx_norm)
        ):
            return "Regulation"
        law_cues = (
            "安全法",
            "保護法",
            "保护法",
            "公司法",
            "銀行法",
            "银行法",
            "證券法",
            "证券法",
            "稅法",
            "税法",
        )
        if (
            norm_name.endswith(("法",))
            and len(norm_name) >= 4
            and any(k in norm_name for k in law_cues)
        ):
            return "Regulation"
        if norm_name.endswith(("規範", "规范")):
            is_normative = (
                any(cue in norm_name for cue in _NORMATIVE_STANDARD_CUES)
                or bool(re.search(r"\b(?:gb|iso|iec|ieee|rfc|nist|jr)\b", low))
                or f"《{norm_name}》" in ctx_norm
                or any(
                    f"{verb}{norm_name}" in ctx_norm or f"{verb}《{norm_name}》" in ctx_norm
                    for verb in ("按照", "根據", "根据", "遵照", "遵守", "遵循", "符合")
                )
            )
            if is_normative:
                return "Regulation"

    # 3. DataStore (promotes both Concept and Technology)
    if (
        low in _DATASTORE_EXACT_NAMES
        or _DATASTORE_EN_RE.search(norm_name)
        or norm_name.endswith(
            (
                "数据库",
                "數據庫",
                "账本",
                "賬本",
                "数据湖",
                "數據湖",
                "数据仓库",
                "數據倉庫",
                "缓存",
                "緩存",
                "金库",
                "金庫",
            )
        )
    ):
        return "DataStore"

    # 4. Service (promotes both Concept and Technology)
    if _SERVICE_EN_RE.search(norm_name) or (
        norm_name.endswith(("网关", "網關", "服务", "服務", "引擎"))
        and norm_name not in {"微服务", "微服務", "云服务", "雲服務", "服务", "服務"}
    ):
        return "Service"

    if base_type == "Concept":
        # 5. Organization (banks, corporations, branches, regulators)
        if low in _ORG_EXACT_NAMES or _ORG_EN_SUFFIX_RE.search(norm_name):
            return "Organization"
        if norm_name.endswith(
            (
                "有限公司",
                "股份有限公司",
                "集團",
                "集团",
                "分行",
                "支行",
                "總行",
                "总行",
                "控股",
                "銀行",
                "银行",
                "管理局",
                "委員會",
                "委员会",
                "協會",
                "协会",
                "交易所",
            )
        ):
            return "Organization"
        if ("銀行" in norm_name or "银行" in norm_name) and not norm_name.endswith(
            ("業務", "业务", "產品", "产品", "服務", "服务", "帳戶", "账户", "系統", "系统")
        ):
            return "Organization"
        if any(k in norm_name for k in ("滙豐", "汇丰")) and not norm_name.endswith(
            ("業務", "业务", "報告", "报告", "披露")
        ):
            return "Organization"

        # 6. Product / Business line
        if norm_name.endswith(
            (
                "業務線",
                "业务线",
                "產品線",
                "产品线",
                "銀行業務",
                "银行业务",
                "理財業務",
                "理财业务",
            )
        ):
            return "Product"

    return base_type


def _infer_entity_type(name: str, context_text: str = "") -> str:
    low = name.lower()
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
    fine = infer_fine_grained_entity_type(name, "Concept", context_text)
    if fine != "Concept":
        return fine
    if any(k in low for k in ("系统", "平台", "模块", "kafka")):
        return "Technology"
    if any(k in low for k in ("团队", "部门", "公司", "组织", "team", "org")):
        return "Organization"
    return "Concept"


_ZH_QUARTER_MAP = {
    "一": "1",
    "二": "2",
    "三": "3",
    "四": "4",
    "1": "1",
    "2": "2",
    "3": "3",
    "4": "4",
}
_EN_QUARTER_WORD_MAP = {"first": "1", "second": "2", "third": "3", "fourth": "4"}
_EN_MONTH_MAP: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}
_PRIOR_PAREN_RE = re.compile(
    r"[（(][^（）()]{0,48}20\d{2}[^（）()]{0,48}(?:為|为|:\s*\d)[^（）()]{0,48}[）)]"
)
_REF_REPORT_CLAUSE_RE = re.compile(
    r"(?:參閱|参阅|載於|载于|詳見|详见)\s*《?20\d{2}\s*年[^。，,\n]{0,24}》?"
)
_CAMEL_IDENT_RE = re.compile(
    r"\b([A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+|[A-Z][A-Za-z0-9]{2,}(?:DB|API|SQL|KV))\b"
)
_LEGAL_ORG_IN_BANNER_RE = re.compile(
    r"([\u4e00-\u9fff]{2,22}(?:銀行|银行|集團|集团|證券|证券|保險|保险|控股|金融|科技|股份)"
    r"(?:[（(][\u4e00-\u9fffA-Za-z]{1,10}[）)])?[\u4e00-\u9fff]{0,8}有限公司|"
    r"香港上海滙豐銀行有限公司|香港上海汇丰银行有限公司|滙豐控股有限公司|汇丰控股有限公司)"
)


def _parse_period_from_segment(text: str) -> str:
    """Extract normalized reporting period ('2026-Q3', '2026-H1', '2025') from a text segment."""
    if not text:
        return ""
    # 1. Explicit Quarter patterns
    m = re.search(r"\bQ([1-4])\s*[-/]?\s*(20\d{2})\b", text, re.IGNORECASE)
    if m:
        return f"{m.group(2)}-Q{m.group(1)}"
    m = re.search(r"\b(20\d{2})\s*[-/]?\s*Q([1-4])\b", text, re.IGNORECASE)
    if m:
        return f"{m.group(1)}-Q{m.group(2)}"
    m = re.search(r"\b([1-4])Q\s*[-/]?\s*(20\d{2})\b", text, re.IGNORECASE)
    if m:
        return f"{m.group(2)}-Q{m.group(1)}"
    m = re.search(r"(20\d{2})\s*年\s*第?\s*([一二三四1-4])\s*(?:個|个)?季度", text)
    if m:
        return f"{m.group(1)}-Q{_ZH_QUARTER_MAP[m.group(2)]}"
    m = re.search(
        r"\b(first|second|third|fourth)\s+quarter\s+(?:of\s+)?(20\d{2})\b",
        text,
        re.IGNORECASE,
    )
    if m:
        return f"{m.group(2)}-Q{_EN_QUARTER_WORD_MAP[m.group(1).lower()]}"
    m = re.search(
        r"截至\s*(20\d{2})\s*年\s*(\d{1,2})\s*月\s*\d{1,2}\s*日\s*止\s*(?:三|3)\s*(?:個|个)月",
        text,
    )
    if m:
        month = int(m.group(2))
        q = (month - 1) // 3 + 1
        return f"{m.group(1)}-Q{q}"

    # 2. Half-Year / Interim patterns
    m = re.search(r"\bH([12])\s*[-/]?\s*(20\d{2})\b", text, re.IGNORECASE)
    if m:
        return f"{m.group(2)}-H{m.group(1)}"
    m = re.search(r"\b(20\d{2})\s*[-/]?\s*H([12])\b", text, re.IGNORECASE)
    if m:
        return f"{m.group(1)}-H{m.group(2)}"
    m = re.search(r"\b([12])H\s*[-/]?\s*(20\d{2})\b", text, re.IGNORECASE)
    if m:
        return f"{m.group(2)}-H{m.group(1)}"
    m = re.search(
        r"截至\s*(20\d{2})\s*年\s*(\d{1,2})\s*月\s*\d{1,2}\s*日\s*止\s*(?:六|6)\s*(?:個|个)月",
        text,
    )
    if m:
        half = "1" if int(m.group(2)) <= 6 else "2"
        return f"{m.group(1)}-H{half}"
    m = re.search(
        r"\bsix\s+months\s+ended\s+(?:30\s+June|June\s+30),?\s*(20\d{2})\b",
        text,
        re.IGNORECASE,
    )
    if m:
        return f"{m.group(1)}-H1"
    m = re.search(r"(20\d{2})\s*年?\s*(?:中期|半年度|上半年)", text)
    if m:
        return f"{m.group(1)}-H1"
    m = re.search(r"(20\d{2})\s*年?\s*下半年", text)
    if m:
        return f"{m.group(1)}-H2"
    m = re.search(
        r"\b(?:(20\d{2})\s+(?:interim|half[- ]year)|"
        r"(?:interim|half[- ]year)(?:\s+report)?\s+(20\d{2}))\b",
        text,
        re.IGNORECASE,
    )
    if m:
        return f"{m.group(1) or m.group(2)}-H1"

    # 3. Full-Year / Annual patterns
    m = re.search(r"\bFY\s*(20\d{2})\b|\b(20\d{2})\s*FY\b", text, re.IGNORECASE)
    if m:
        return m.group(1) or m.group(2)
    m = re.search(
        r"(20\d{2})\s*年?\s*(?:年報|年报|年度報告|年度报告|年度財務報告|年度财务报告)",
        text,
    )
    if m:
        return m.group(1)
    m = re.search(
        r"截至\s*(20\d{2})\s*年\s*12\s*月\s*31\s*日\s*止\s*年度",
        text,
    )
    if m:
        return m.group(1)
    m = re.search(
        r"\b(?:(20\d{2})\s+annual\s+report|annual\s+report(?:\s+and\s+accounts)?\s+(20\d{2}))\b",
        text,
        re.IGNORECASE,
    )
    if m:
        return m.group(1) or m.group(2)
    return ""


def _extract_period_and_as_of(title: str, early_text: str) -> tuple[str, str]:
    """Extract (effective_period, as_of) from document title and opening chunks."""
    clean_body = _PRIOR_PAREN_RE.sub("", early_text)
    clean_body_no_ref = _REF_REPORT_CLAUSE_RE.sub("", clean_body)

    period = _parse_period_from_segment(title)
    if not period:
        # Check first 600 chars (cover / opening sentence) before broader early chunks
        period = _parse_period_from_segment(clean_body_no_ref[:600]) or _parse_period_from_segment(
            clean_body_no_ref[:3500]
        )

    expected_year = period[:4] if len(period) >= 4 and period[:4].isdigit() else ""
    expected_month: int | None = None
    if period.endswith("-Q1"):
        expected_month = 3
    elif period.endswith(("-Q2", "-H1")):
        expected_month = 6
    elif period.endswith("-Q3"):
        expected_month = 9
    elif period.endswith(("-Q4", "-H2")) or (len(period) == 4 and period.isdigit()):
        expected_month = 12

    candidates: list[tuple[int, int, str]] = []  # (score, order_idx, iso_date)
    combined_sources = ((title, True), (clean_body[:4000], False))
    order_counter = 0

    def _add_candidate(
        year: int,
        month: int,
        day: int,
        src_text: str,
        start_pos: int,
        in_title: bool,
    ) -> None:
        nonlocal order_counter
        if not (1 <= month <= 12 and 1 <= day <= 31):
            return
        iso = f"{year:04d}-{month:02d}-{day:02d}"
        prefix_ctx = src_text[max(0, start_pos - 18) : start_pos].lower()
        score = 0
        if in_title:
            score += 4
        if any(cue in prefix_ctx for cue in ("截至", "於", "于", "as at", "as of", "ended")):
            score += 4
        if expected_year and f"{year:04d}" == expected_year:
            score += 5
            if expected_month is not None and month == expected_month:
                score += 10
        candidates.append((score, -order_counter, iso))
        order_counter += 1

    for seg, is_title in combined_sources:
        for m in re.finditer(r"\b(20\d{2})[-/](0?[1-9]|1[0-2])[-/](0?[1-9]|[12]\d|3[01])\b", seg):
            _add_candidate(
                int(m.group(1)), int(m.group(2)), int(m.group(3)), seg, m.start(), is_title
            )
        for m in re.finditer(
            r"(20\d{2})\s*年\s*(1[0-2]|0?[1-9])\s*月\s*(3[01]|[12]\d|0?[1-9])\s*日", seg
        ):
            _add_candidate(
                int(m.group(1)), int(m.group(2)), int(m.group(3)), seg, m.start(), is_title
            )
        for m in re.finditer(
            r"\b(3[01]|[12]\d|0?[1-9])\s+"
            r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
            r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
            r"\s+(20\d{2})\b",
            seg,
            re.IGNORECASE,
        ):
            _add_candidate(
                int(m.group(3)),
                _EN_MONTH_MAP[m.group(2).lower()],
                int(m.group(1)),
                seg,
                m.start(),
                is_title,
            )
        for m in re.finditer(
            r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
            r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
            r"\s+(3[01]|[12]\d|0?[1-9]),?\s+(20\d{2})\b",
            seg,
            re.IGNORECASE,
        ):
            _add_candidate(
                int(m.group(3)),
                _EN_MONTH_MAP[m.group(1).lower()],
                int(m.group(2)),
                seg,
                m.start(),
                is_title,
            )

    as_of = max(candidates)[2] if candidates else ""
    return period, as_of


def _extract_subject_from_banner(banner: str, body_text: str) -> tuple[str, str] | None:
    """Extract an embedded Organization, Service, or DataStore subject from a title/H1 banner."""
    norm = unicodedata.normalize("NFKC", banner or "").strip()
    if not norm:
        return None

    # 1. Explicit legal Organization inside banner
    m_org = _LEGAL_ORG_IN_BANNER_RE.search(norm)
    if m_org:
        return m_org.group(1).strip(), "Organization"

    # 2. Known reporting issuer abbreviations (HBAP / HSBC HK / 滙豐)
    low_banner = norm.lower()
    if re.search(r"\bhbap\b|\bhsbc\s+hk\b|香港滙豐|汇丰香港", low_banner) or (
        any(k in low_banner for k in ("hsbc", "滙豐", "汇丰"))
        and _DOC_BANNER_PERIOD_CUE_RE.search(norm)
    ):
        m_body_hsbc = re.search(
            r"(香港上海滙豐銀行有限公司|香港上海汇丰银行有限公司|滙豐銀行（中國）有限公司|滙豐控股有限公司)",
            body_text,
        )
        if m_body_hsbc:
            return m_body_hsbc.group(1), "Organization"
        if (
            re.search(r"\bhbap\b|\bhsbc\s+hk\b|香港滙豐|汇丰香港", low_banner)
            or any("\u4e00" <= ch <= "\u9fff" for ch in body_text)
            or "chn" in low_banner
        ):
            return "香港上海滙豐銀行有限公司", "Organization"
        return "The Hongkong and Shanghai Banking Corporation Limited", "Organization"

    # 3. Embedded CamelCase / technical Service or DataStore identifier (PaymentGateway, DataVault)
    skip_acronyms = {
        "LIVE",
        "DOC",
        "CHN",
        "SLA",
        "PDF",
        "API",
        "KPI",
        "HKFRS",
        "HKAS",
        "IFRS",
    }
    for m_id in _CAMEL_IDENT_RE.finditer(norm):
        ident = m_id.group(1)
        if ident.upper() in skip_acronyms:
            continue
        fine = infer_fine_grained_entity_type(ident, "Concept", body_text[:1000])
        if fine in {"Service", "DataStore", "Organization", "Product"}:
            return ident, fine

    # 4. Leading named Chinese Service / DataStore in banner (e.g. "订单服务治理与 SLA 规范")
    m_zh_comp = re.match(
        r"^([\u4e00-\u9fffA-Za-z0-9]{2,14}(?:数据库|數據庫|账本|賬本|网关|網關|服务|服務|引擎))",
        norm,
    )
    if m_zh_comp:
        cand = m_zh_comp.group(1)
        if not any(g in cand for g in ("微服务", "微服務", "云服务", "雲服務")):
            fine = infer_fine_grained_entity_type(cand, "Concept", body_text[:1000])
            if fine in {"Service", "DataStore"}:
                return cand, fine

    # 5. If banner is not a document-genre wrapper or generic heading, check if it is a subject
    if not _is_generic_heading(norm) and not _is_document_banner_heading(norm):
        fine = infer_fine_grained_entity_type(norm, "Concept", body_text[:1000])
        if fine in {"Organization", "Service", "DataStore", "Product"}:
            return norm, fine

    return None


def _derive_fallback_topic_name(first_h1: str, title: str) -> str:
    """Derive a clean Concept topic label for generic notes without any named business entity."""
    raw = unicodedata.normalize("NFKC", first_h1 or title or "").strip()
    if not raw or _is_generic_heading(raw):
        raw = unicodedata.normalize("NFKC", title or "DomainSubject").strip()
    stripped = raw
    wrapper_suffixes = (
        "规范",
        "規範",
        "协议",
        "協議",
        "指南",
        "手册",
        "手冊",
        "说明",
        "說明",
        "文档",
        "文檔",
    )
    for sfx in wrapper_suffixes:
        if stripped.endswith(sfx) and len(stripped) > len(sfx) + 1:
            stripped = stripped[: -len(sfx)].strip()
            break
    cleaned = _clean_entity_name(stripped) or _clean_phrase(raw, max_len=28) or "DomainSubject"
    return cleaned


def build_document_dissection(
    document: Document,
    result: ExtractionResult,
    *,
    document_context: dict[str, str] | None = None,
    chunks: list[Chunk] | None = None,
) -> DocumentDissection:
    """Build a DocumentDissection snapshot including grounded document_context in summary."""
    ctx = dict(document_context or {})
    if not ctx and chunks is not None:
        ctx = DocumentOntologyDissector().extract_document_context(
            document, chunks, result.entities
        )

    ent_by_id = {e.id: e for e in result.entities}
    link_status_counts: dict[str, int] = {}
    formatted_links: list[dict[str, Any]] = []
    for lk in result.links:
        link_status_counts[lk.status] = link_status_counts.get(lk.status, 0) + 1
        src_ent = ent_by_id.get(lk.source_entity_id)
        tgt_ent = ent_by_id.get(lk.target_entity_id)
        formatted_links.append(
            {
                "id": lk.id,
                "source_id": lk.source_entity_id,
                "source": src_ent.name if src_ent else lk.source_entity_id,
                "relation_type": lk.relation_type,
                "target_id": lk.target_entity_id,
                "target": tgt_ent.name if tgt_ent else lk.target_entity_id,
                "status": lk.status,
                "condition": lk.condition,
                "evidence_excerpt": lk.evidence_excerpt,
                "properties": lk.properties,
                "weight": lk.weight,
            }
        )

    formatted_entities = [
        {
            "id": e.id,
            "name": e.name,
            "entity_type": e.entity_type,
            "aliases": e.aliases,
            "properties": e.properties,
            "summary": e.summary,
        }
        for e in result.entities
    ]
    return DocumentDissection(
        document_id=document.id,
        title=document.title,
        format=document.format.value,
        entities=formatted_entities,
        links=formatted_links,
        rules=result.rules,
        constraints=result.constraints,
        summary={
            "entity_count": len(formatted_entities),
            "entities_with_properties": sum(1 for e in result.entities if e.properties),
            "link_count": len(formatted_links),
            "link_status_counts": link_status_counts,
            "rule_count": len(result.rules),
            "constraint_count": len(result.constraints),
            "document_context": ctx,
        },
    )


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
        self.last_document_context: dict[str, str] = {
            "primary_subject_name": "",
            "primary_subject_type": "",
            "effective_period": "",
            "as_of": "",
        }

    def extract_document_context(
        self,
        document: Document,
        chunks: list[Chunk],
        entities: list[EntityInstance] | None = None,
    ) -> dict[str, str]:
        """Identify the Primary Business Subject, ObjectType, effective_period, and as_of date."""
        title_norm = _normalize_chunk_text(document.title or "").strip()
        early_chunks = chunks[:12]
        early_text = "\n".join(
            _normalize_chunk_text(_CODE_FENCE_RE.sub("", c.content)) for c in early_chunks
        )
        if not early_text and document.markdown:
            early_text = _normalize_chunk_text(_CODE_FENCE_RE.sub("", document.markdown[:12000]))

        effective_period, as_of = _extract_period_and_as_of(title_norm, early_text)

        first_h1 = ""
        for raw_line in early_text.splitlines():
            m_h1 = re.match(r"^\s*#\s+(.+?)\s*$", raw_line)
            if m_h1:
                cand_h1 = m_h1.group(1).strip()
                if cand_h1 and not _PAGE_HEADING_RE.match(cand_h1):
                    first_h1 = cand_h1
                    break
        if not first_h1 and early_chunks and early_chunks[0].metadata.heading_path:
            h0 = unicodedata.normalize("NFKC", early_chunks[0].metadata.heading_path[0]).strip()
            if h0 and not _PAGE_HEADING_RE.match(h0):
                first_h1 = h0

        subj_name = ""
        subj_type = ""

        # 1. Explicit reporting issuer declaration in filing prose
        m_rep = _REPORTING_ENTITY_RE.search(early_text)
        if m_rep:
            subj_name = m_rep.group(1).strip()
            subj_type = "Organization"
        else:
            m_en_rep = _EN_REPORTING_ENTITY_RE.search(early_text)
            if m_en_rep and (
                "hbap" in early_text.lower()
                or "the bank" in early_text.lower()
                or "this document" in early_text.lower()
            ):
                if "香港上海滙豐銀行有限公司" in early_text:
                    subj_name = "香港上海滙豐銀行有限公司"
                else:
                    subj_name = m_en_rep.group(1).strip()
                subj_type = "Organization"

        # 2. Subject named in H1 or document title (including HBAP / HSBC / Service / DataStore)
        if not subj_name:
            banner_hit = _extract_subject_from_banner(
                first_h1, early_text
            ) or _extract_subject_from_banner(title_norm, early_text)
            if banner_hit is not None:
                subj_name, subj_type = banner_hit

        if not subj_name:
            m_alt = _REPORTING_ENTITY_ALT_RE.search(early_text[:3000])
            if m_alt:
                subj_name = m_alt.group(1).strip()
                subj_type = "Organization"

        # 3. Primary business subject in entities or early structure (when H1/title is generic)
        if not subj_name:
            cand_scores: dict[str, tuple[float, int, str, str]] = {}
            order_seq = 0

            def _add_cand(raw_nm: str, hint_type: str, weight: float) -> None:
                nonlocal order_seq
                cleaned = _clean_entity_name(raw_nm)
                if (
                    not _is_valid_entity_name(cleaned)
                    or _is_generic_heading(cleaned)
                    or _is_document_banner_heading(cleaned, title_norm)
                ):
                    return
                base_t = hint_type if hint_type not in {"", "Document"} else "Concept"
                fine_t = (
                    infer_fine_grained_entity_type(cleaned, base_t, early_text[:1500])
                    if base_t in {"Concept", "Technology"}
                    else base_t
                )
                if fine_t not in {"Organization", "Service", "DataStore", "Product"}:
                    return
                norm_k = normalize_entity_name(cleaned)
                prev = cand_scores.get(norm_k)
                if prev is None:
                    cand_scores[norm_k] = (weight, -order_seq, cleaned, fine_t)
                    order_seq += 1
                else:
                    cand_scores[norm_k] = (prev[0] + weight, prev[1], prev[2], prev[3])

            for ent in entities or []:
                if ent.entity_type == "Document":
                    continue
                _add_cand(ent.name, ent.entity_type, 3.0 + (2.0 if ent.properties else 0.0))

            for ch in early_chunks[:6]:
                for hp in ch.metadata.heading_path:
                    _add_cand(hp, "Concept", 4.5)

            for raw_line in early_text[:4500].splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                m_sub_h = re.match(r"^#{2,4}\s+(.+?)\s*$", line)
                if m_sub_h:
                    _add_cand(m_sub_h.group(1), "Concept", 5.0)
                    continue
                if line.startswith(("【", "「")) and len(line) <= 32:
                    m_br = _BRACKET_ENTITY_RE.search(line)
                    if m_br:
                        _add_cand(m_br.group(1), "Concept", 4.0)
                        continue
                for m_id in _CAMEL_IDENT_RE.finditer(line):
                    ident = m_id.group(1)
                    bonus = 1.5 if line.startswith(ident) else 0.0
                    _add_cand(ident, "Concept", 2.5 + bonus)
                for m_zh_s in re.finditer(
                    r"([\u4e00-\u9fffA-Za-z0-9]{2,12}(?:数据库|數據庫|账本|賬本|网关|網關|服务|服務|引擎))",
                    line,
                ):
                    tok = m_zh_s.group(1)
                    if not any(g in tok for g in ("微服务", "微服務", "云服务", "雲服務")):
                        _add_cand(tok, "Concept", 2.0)

            if cand_scores:
                best = max(cand_scores.values())
                subj_name, subj_type = best[2], best[3]

        # 4. Clean fallback to a topic Concept (never Document!) when no business subject exists
        if not subj_name:
            subj_name = _derive_fallback_topic_name(first_h1, title_norm)
            subj_type = infer_fine_grained_entity_type(subj_name, "Concept", early_text[:1000])
            if subj_type == "Document":
                subj_type = "Concept"

        return {
            "primary_subject_name": subj_name,
            "primary_subject_type": subj_type or "Concept",
            "effective_period": effective_period,
            "as_of": as_of,
        }

    def build_document_dissection(
        self,
        document: Document,
        result: ExtractionResult,
        *,
        chunks: list[Chunk] | None = None,
        document_context: dict[str, str] | None = None,
    ) -> DocumentDissection:
        """Build a DocumentDissection view populated with grounded document_context."""
        ctx = document_context
        if not ctx:
            if any(self.last_document_context.values()):
                ctx = dict(self.last_document_context)
            elif chunks is not None:
                ctx = self.extract_document_context(document, chunks, result.entities)
        return build_document_dissection(
            document,
            result,
            document_context=ctx,
            chunks=chunks,
        )

    def dissect(
        self,
        document: Document,
        chunks: list[Chunk],
        base_entities: list[EntityInstance],
        base_links: list[RelationLink],
        *,
        use_llm: bool | None = None,
        prefer_llm_entities: bool = False,
    ) -> ExtractionResult:
        """Enrich entities/links and extract stateful links, business rules, and constraints."""
        entities_by_norm: dict[str, EntityInstance] = {}
        entities_list: list[EntityInstance] = []
        doc_sample_ctx = "\n".join(
            _normalize_chunk_text(c.content) for c in chunks[:6]
        )[:4000]

        for ent in base_entities:
            copied = ent.model_copy(deep=True)
            if copied.entity_type == "Document":
                # Keep provenance Document node untouched and out of business entity lookup
                copied.properties = _sanitize_properties(
                    copied.properties, preserve_doc_meta=True
                )
                entities_list.append(copied)
                continue
            if copied.entity_type in {"Concept", "Technology"}:
                copied.entity_type = infer_fine_grained_entity_type(
                    copied.name, copied.entity_type, doc_sample_ctx
                )
            copied.properties = _sanitize_properties(copied.properties)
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
            context_text: str = "",
        ) -> EntityInstance | None:
            cleaned = _clean_entity_name(raw_name)
            if not _is_valid_entity_name(cleaned):
                return None
            clean_props = _sanitize_properties(properties)
            eff_ctx = context_text or doc_sample_ctx
            if entity_type is None:
                resolved_type = _infer_entity_type(cleaned, eff_ctx)
            elif entity_type in {"Concept", "Technology"}:
                resolved_type = infer_fine_grained_entity_type(cleaned, entity_type, eff_ctx)
            else:
                resolved_type = entity_type

            norm = normalize_entity_name(cleaned)
            existing = entities_by_norm.get(norm)
            if existing is not None:
                if (
                    existing.entity_type in {"Concept", "Technology"}
                    and resolved_type not in {"Concept", "Technology", "Document"}
                ):
                    existing.entity_type = resolved_type
                if clean_props:
                    existing.properties = merge_properties(existing.properties, clean_props)
                if chunk_id and chunk_id not in existing.source_chunk_ids:
                    existing.source_chunk_ids.append(chunk_id)
                return existing
            ent = EntityInstance(
                id=str(uuid.uuid4()),
                name=cleaned,
                entity_type=resolved_type,
                properties=clean_props,
                source_doc_ids=[document.id],
                source_chunk_ids=[chunk_id] if chunk_id else [],
            )
            entities_list.append(ent)
            entities_by_norm[norm] = ent
            return ent

        doc_ctx = self.extract_document_context(document, chunks, entities_list)
        self.last_document_context = dict(doc_ctx)
        primary_subject_name = doc_ctx["primary_subject_name"] or _derive_fallback_topic_name(
            "", document.title
        )
        primary_subject_type = doc_ctx["primary_subject_type"] or "Concept"
        if primary_subject_type == "Document":
            primary_subject_type = "Concept"
        default_entity_name = primary_subject_name
        first_chunk_id = chunks[0].id if chunks else None

        primary_subject_entity: EntityInstance | None = entities_by_norm.get(
            normalize_entity_name(primary_subject_name)
        )
        if (
            primary_subject_entity is not None
            and primary_subject_entity.entity_type in {"Concept", "Technology"}
            and primary_subject_type not in {"Concept", "Technology"}
        ):
            primary_subject_entity.entity_type = primary_subject_type

        def get_or_create_primary_subject(cid: str | None = None) -> EntityInstance | None:
            nonlocal primary_subject_entity
            if primary_subject_entity is None:
                primary_subject_entity = ensure_entity(
                    primary_subject_name,
                    entity_type=primary_subject_type,
                    chunk_id=cid or first_chunk_id,
                )
            return primary_subject_entity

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

        # Eagerly materialize explicit reporting Organization if declared in filing prose
        for chunk in chunks[:10]:
            norm_head = _normalize_chunk_text(chunk.content)
            m_rep = _REPORTING_ENTITY_RE.search(norm_head) or _REPORTING_ENTITY_ALT_RE.search(
                norm_head
            )
            if m_rep:
                rep_ent = ensure_entity(
                    m_rep.group(1),
                    entity_type="Organization",
                    chunk_id=chunk.id,
                )
                if rep_ent is not None:
                    primary_subject_entity = rep_ent
                    default_entity_name = rep_ent.name
                    break

        # Scan every chunk deterministically
        for chunk in chunks:
            cleaned_chunk = _normalize_chunk_text(_CODE_FENCE_RE.sub("", chunk.content))
            raw_heading = (
                chunk.metadata.heading_path[-1] if chunk.metadata.heading_path else ""
            )
            active_heading = (
                raw_heading
                if (
                    raw_heading
                    and not _is_generic_heading(raw_heading)
                    and not _is_document_banner_heading(raw_heading, document.title)
                )
                else ""
            )
            active_entity: EntityInstance | None = (
                entities_by_norm.get(normalize_entity_name(active_heading))
                if active_heading
                else primary_subject_entity
            )

            def resolve_property_target(
                heading: str,
                cid: str,
            ) -> EntityInstance | None:
                nonlocal active_entity
                if active_entity is not None:
                    return active_entity
                if (
                    not prefer_llm_entities
                    and heading
                    and not _is_document_banner_heading(heading, document.title)
                ):
                    clean_h = _clean_heading_entity_name(heading)
                    if clean_h and not _is_generic_heading(clean_h):
                        ent = ensure_entity(clean_h, chunk_id=cid)
                        if ent is not None:
                            active_entity = ent
                            return ent
                subj = get_or_create_primary_subject(cid)
                if subj is not None:
                    active_entity = subj
                return subj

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
                    if (
                        head_txt
                        and not _is_generic_heading(head_txt)
                        and not _is_document_banner_heading(head_txt, document.title)
                    ):
                        active_heading = head_txt
                        active_entity = entities_by_norm.get(normalize_entity_name(head_txt))
                    else:
                        active_heading = ""
                        active_entity = primary_subject_entity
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

                # Markdown table rows -> bind columns as entity properties with strict slot hygiene
                if _MD_TABLE_SEP_RE.match(line):
                    continue
                m_tbl = _MD_TABLE_ROW_RE.match(line)
                if m_tbl:
                    cells = [_clean_phrase(c, 60) for c in m_tbl.group(1).split("|")]
                    if not table_headers:
                        table_headers = cells
                    elif len(cells) >= 2:
                        raw_key_cell = cells[0]
                        val_cells = cells[1:]
                        if _is_row_index_cell(raw_key_cell) and len(cells) >= 3:
                            raw_key_cell = cells[1]
                            val_cells = cells[2:]
                        has_pct_suffix = "(%)" in unicodedata.normalize("NFKC", raw_key_cell)
                        row_key = _clean_property_key(raw_key_cell)
                        non_empty_vals = [
                            c for c in val_cells if _is_meaningful_property_value(c)
                        ]
                        if (
                            has_pct_suffix
                            and non_empty_vals
                            and re.match(r"^[+-]?\d+(?:,\d+)*(?:\.\d+)?$", non_empty_vals[0])
                        ):
                            non_empty_vals[0] = f"{non_empty_vals[0]}%"
                        row_val = " | ".join(non_empty_vals)
                        if is_valid_property_key(row_key) and row_val:
                            target = resolve_property_target(active_heading, chunk.id)
                            if target is not None:
                                target.properties = merge_properties(
                                    target.properties, {row_key: row_val}
                                )
                    continue
                table_headers = []

                # Flattened PDF regulatory/financial percentage ratio table rows (e.g. KM1/LR2)
                for m_pct_row in _PDF_PCT_TABLE_ROW_RE.finditer(line):
                    lbl = _clean_property_key(m_pct_row.group("label"))
                    val_s = m_pct_row.group("val").strip()
                    if not lbl or "下限前" in lbl or not is_valid_property_key(lbl):
                        continue
                    target = resolve_property_target(active_heading, chunk.id)
                    if target is not None:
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
                            metric = _clean_property_key(m_kpi.group("metric"))
                            val = m_kpi.group("val").strip()
                            delta = (m_kpi.group("delta") or "").strip()
                            prior = (m_kpi.group("prior") or "").strip()
                            formatted = val
                            if delta:
                                formatted = f"{val} ({delta})"
                            if prior:
                                formatted = f"{formatted} [{prior}]"
                            if is_valid_property_key(metric):
                                target = resolve_property_target(active_heading, chunk.id)
                                if target is not None:
                                    target.properties = merge_properties(
                                        target.properties, {metric: formatted}
                                    )

                # Key: Value property lines (e.g. "- 负责人：张明" / "SLA: 99.95%")
                m_kv = _KV_LINE_RE.match(line)
                if m_kv:
                    k_raw = _clean_property_key(m_kv.group(1))
                    v_raw = _clean_phrase(m_kv.group(2), 100)
                    if (
                        is_valid_property_key(k_raw)
                        and _is_meaningful_property_value(v_raw)
                        and not v_raw.startswith("//")
                    ):
                        target = resolve_property_target(active_heading, chunk.id)
                        if target is not None:
                            has_struct_val = bool(
                                re.search(
                                    r"\d+(?:\.\d+)?\s*(?:%|ms|s|小时|分钟|天|元|港元|美元|bps|v\d)?|"
                                    r"^[vV]\d+\.\d+",
                                    v_raw,
                                )
                            )
                            _non_prop_labels = frozenset(
                                {
                                    "禁止",
                                    "严禁",
                                    "约束",
                                    "注意",
                                    "提示",
                                    "说明",
                                    "示例",
                                    "纠正",
                                    "不评估",
                                    "为何在此",
                                }
                            )
                            is_option_or_label = target.entity_type in {
                                "Concept",
                                "Document",
                            } and (
                                " / " in k_raw
                                or k_raw in _non_prop_labels
                                or (prefer_llm_entities and not has_struct_val)
                            )
                            is_prose_def = is_option_or_label or (
                                target.entity_type in {"Concept", "Document"}
                                and (
                                    "→" in v_raw
                                    or "；" in v_raw
                                    or ";" in v_raw
                                    or (
                                        not has_struct_val
                                        and (
                                            ("，" in v_raw or "," in v_raw)
                                            and len(v_raw) > 14
                                            or len(v_raw) > 32
                                        )
                                    )
                                )
                            )
                            if not is_prose_def:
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

                # 2a. Bracketed entities & referenced external financial reports inside prose
                mentioned_in_sent: list[str] = []
                for m_br in _BRACKET_ENTITY_RE.finditer(sent):
                    e = ensure_entity(m_br.group(1), chunk_id=chunk.id, context_text=sent)
                    if e is not None and e.name not in mentioned_in_sent:
                        mentioned_in_sent.append(e.name)
                for m_ref in _REFERENCED_FILING_RE.finditer(sent):
                    rep_e = ensure_entity(
                        m_ref.group("rep"),
                        entity_type="FinancialReport",
                        chunk_id=chunk.id,
                        context_text=sent,
                    )
                    if rep_e is not None and rep_e.name not in mentioned_in_sent:
                        mentioned_in_sent.append(rep_e.name)

                # 2b. Inline Chinese "X的Y为Z" property extraction
                for m_prop in _INLINE_ZH_PROP_RE.finditer(sent):
                    e_name, p_name, p_val = m_prop.group(1), m_prop.group(2), m_prop.group(3)
                    p_clean = _clean_property_key(p_name)
                    v_clean = _clean_phrase(p_val, 40)
                    if is_valid_property_key(p_clean) and _is_meaningful_property_value(v_clean):
                        ent_obj = ensure_entity(
                            e_name,
                            properties={p_clean: v_clean},
                            chunk_id=chunk.id,
                            context_text=sent,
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
                        src_e = ensure_entity(
                            m_lk.group("src"), chunk_id=chunk.id, context_text=sent
                        )
                        tgt_e = ensure_entity(
                            m_lk.group("tgt"), chunk_id=chunk.id, context_text=sent
                        )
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
                        m_std.group("new"),
                        entity_type="Regulation",
                        chunk_id=chunk.id,
                        context_text=sent,
                    )
                    old_std = ensure_entity(
                        m_std.group("old"),
                        entity_type="Regulation",
                        chunk_id=chunk.id,
                        context_text=sent,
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
                for m_gov in _ZH_GOVERNED_BY_RE.finditer(sent):
                    reg_e = ensure_entity(
                        m_gov.group("reg"),
                        entity_type="Regulation",
                        chunk_id=chunk.id,
                        context_text=sent,
                    )
                    gov_subject = primary_subject_entity
                    if gov_subject is None and primary_subject_type in {
                        "Organization",
                        "Service",
                        "DataStore",
                        "Product",
                    }:
                        gov_subject = get_or_create_primary_subject(chunk.id)
                    if reg_e and gov_subject:
                        add_stateful_link(
                            gov_subject,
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

                # 2f. Constraints (prefer business subject over Regulation/Report citations)
                non_reg_mentions = [
                    nm
                    for nm in mentioned_in_sent
                    if (
                        (ent_m := entities_by_norm.get(normalize_entity_name(nm))) is None
                        or ent_m.entity_type not in {"Regulation", "FinancialReport", "Document"}
                    )
                ]
                fallback_ent = (
                    non_reg_mentions[0]
                    if non_reg_mentions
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
