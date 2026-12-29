"""Multi-tier cross-document entity resolution and merge governance.

Provides zero-dependency Traditional/HK-variant -> Simplified CJK character folding,
PDF CJK whitespace normalization, conservative corporate-suffix & bilingual acronym
stemming, ontology type compatibility & promotion rules, strict numeric/period/version
non-collision guards, 4-tier matching, and ranked duplicate merge suggestions.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from typing import Any

from doc_tor.models.ontology import EntityInstance

# ---------------------------------------------------------------------------
# 1. Zero-dependency Traditional / HK-variant -> Simplified CJK Folding Table
# ---------------------------------------------------------------------------

# Space-separated 2-char "TradSimp" pairs (pair[0] -> pair[1], strictly 1-to-1).
# Covers 750+ high-frequency Traditional & Hong Kong variant Hanzi across banking,
# finance, accounting, corporate governance, regulatory law, software systems, and prose.
_TRAD_TO_SIMP_PAIRS: tuple[str, ...] = (
    # Banking, Finance, Accounting, Capital, Liquidity & Tax
    "滙汇 匯汇 豐丰 銀银 業业 條条 賬账 帳账 報报 財财 務务 機机 構构 處处 證证 監监 "
    "會会 資资 產产 負负 債债 東东 佔占 潤润 淨净 凈净 額额 風风 險险 緩缓 衝冲 沖冲 "
    "槓杠 桿杆 穩稳 動动 蓋盖 虧亏 損损 總总 體体 實实 際际 遲迟 斷断 庫库 網网 關关 "
    "規规 範范 協协 議议 據据 數数 國国 準准 則则 貸贷 撥拨 備备 權权 價价 長长 開开 "
    "發发 運运 營营 維维 護护 連连 點点 線线 綫线 級级 類类 項项 專专 門门 亞亚 歐欧 "
    "灣湾 區区 滬沪 粵粤 稅税 費费 幣币 鈔钞 錢钱 贖赎 購购 買买 賣卖 銷销 賺赚 賠赔 "
    "償偿 還还 儲储 兌兑 換换 結结 盤盘 攤摊 舊旧 減减 計计 劃划 預预 決决 審审 驗验 "
    "評评 籌筹 標标 籤签 簽签 約约 訂订 單单 憑凭 餘余 墊垫 應应 脹胀 縮缩 緊紧 寬宽 "
    "鬆松 頭头 違违 壞坏 轉转 讓让 質质 擔担 託托 貼贴 現现 貨货 組组 倉仓 對对 紅红 "
    "積积 繳缴 賦赋 賑赈 賒赊 賊贼 賄贿 賂赂 賃赁 賅赅 賚赉 賜赐 賞赏 賢贤 賤贱 賭赌 "
    "賴赖 賽赛 贄贽 贅赘 贈赠 贊赞 贏赢 贓赃 贛赣 貝贝 貞贞 貢贡 貧贫 販贩 貪贪 貫贯 "
    "責责 貯贮 貰贳 貲赀 貳贰 貴贵 貶贬 貺贶 貽贻 貿贸 賀贺 賁贲 賈贾 賓宾 賕赇 賙赒 "
    "賡赓 賧赕 賫赍 賵赗 賻赙 賾赜 贋赝 贍赡 贐赆 贔赑 贗赝",
    # Corporate Governance, Institutions, Regions & Legal/Regulatory
    "團团 織织 聯联 執执 獨独 員员 經经 廳厅 課课 隊队 屬属 辦办 櫃柜 檯台 臺台 颱台 "
    "蘇苏 閩闽 魯鲁 晉晋 陝陕 隴陇 遼辽 瓊琼 寧宁 環环 華华 倫伦 紐纽 盧卢 爾尔 達达 "
    "恆恒 設设 農农 郵邮 興兴 壽寿 誠诚 騰腾 訊讯 記记 黃黄 鴻鸿 龍龙 鐵铁 電电 燈灯 "
    "氣气 領领 細细 頒颁 佈布 廢废 補补 節节 冊册 號号 訴诉 訟讼 糾纠 紛纷 罰罚 懲惩 "
    "詐诈 敗败 內内 許许 註注 認认 強强 嚴严 義义 轄辖 憲宪 辯辩 讞谳 譴谴 譽誉 讀读 "
    "變变 讒谗 讖谶 讚赞 讜谠 討讨 訐讦 訓训 訕讪 訖讫 訛讹 訝讶 訣诀 訥讷 訪访 訶诃 "
    "診诊 証证 詁诂 詆诋 詒诒 詔诏 詖诐 詗诇 詘诎 詛诅 詞词 詠咏 詡诩 詢询 詣诣 試试 "
    "詩诗 詫诧 詬诟 詭诡 詮诠 詰诘 話话 該该 詳详 詼诙 詿诖 誅诛 誇夸 誌志 誑诳 誒诶 "
    "誕诞 誘诱 誚诮 語语 誡诫 誣诬 誤误 誥诰 誦诵 誨诲 說说 誰谁 誹诽 誼谊 調调 諂谄 "
    "諄谆 談谈 諉诿 請请 諍诤 諏诹 諑诼 諒谅 論论 諗谂 諛谀 諜谍 諝谞 諡谥 諞谝 諠喧 "
    "諤谔 諦谛 諧谐 諫谏 諭谕 諮咨 諱讳 諳谙 諶谌 諷讽 諸诸 諺谚 諼谖 諾诺 謀谋 謁谒 "
    "謂谓 謄誊 謅诌 謊谎 謎谜 謐谧 謔谑 謖谡 謗谤 謙谦 講讲 謝谢 謠谣 謨谟 謫谪 謬谬 "
    "謳讴 謹谨 謾谩 譁哗 譎谲 譏讥 識识 譙谯 譚谭 譜谱 譫谵 譯译",
    # Software Architecture, Systems, Data, Security & Operations
    "統统 軟软 絡络 雲云 載载 鏡镜 虛虚 擬拟 進进 異异 併并 並并 蹤踪 響响 頻频 帶带 "
    "時时 離离 災灾 復复 複复 滾滚 遷迁 測测 參参 欄栏 鍵键 視视 圖图 檢检 係系 繫系 "
    "鑰钥 雜杂 湊凑 擊击 禦御 牆墙 終终 戶户 碼码 陸陆 狀状 態态 觸触 過过 駁驳 絕绝 "
    "凍冻 棄弃 啟启 啓启 閉闭 刪删 創创 濾滤 頁页 導导 傳传 閱阅 廣广 檔档 腦脑 驅驱 "
    "佇伫 棧栈 幀帧 叢丛 閘闸 閥阀 閾阈 爍烁 潰溃 駭骇 竊窃 竄窜 偽伪 僞伪 鑄铸 鑑鉴 "
    "鑒鉴 鑌镔 鑲镶 鑷镊 鑼锣 鑽钻 鑾銮 鑿凿 釷钍 釧钏 釣钓 鈦钛 鈍钝 鈴铃 鈷钴 鈽钚 "
    "鈾铀 鈿钿 鉀钾 鉅钜 鉉铉 鉑铂 鉗钳 鉚铆 鉛铅 鉞钺 鉢钵 鉤钩 鉦钲 鉬钼 鉭钽 鉸铰 "
    "鉺铒 鉻铬 鉿铪 銃铳 銅铜 銑铣 銓铨 銖铢 銘铭 銚铫 銜衔 銠铑 銹锈 銻锑 銼锉 鋁铝 "
    "鋃锒 鋅锌 鋇钡 鋌铤 鋏铗 鋒锋 鋪铺 鋰锂 鋸锯 鋼钢 錄录 錐锥 錒锕 錕锟 錘锤 錙锱 "
    "錚铮 錛锛 錟锬 錠锭 錡锜 錦锦 錨锚 錫锡 錮锢 錯错 錳锰 錶表 鍊链 鍋锅 鍍镀 鍔锷 "
    "鍘铡 鍛锻 鍥锲 鍇锴 鍬锹 鍰锾 鍼针 鍾钟 鐘钟 鎂镁 鎊镑 鎔镕 鎖锁 鎘镉 鎚锤 鎛镈 "
    "鎢钨 鎣蓥 鎧铠 鎩铩 鎬镐 鎮镇 鎰镒 鎳镍 鏃镞 鏈链 鏌镆 鏍镙 鏑镝 鏗铿 鏘锵 鏜镗 "
    "鏝镘 鏞镛 鏟铲 鏢镖 鏤镂 鏽锈 鐃铙 鐐镣 鐒铹 鐔镡 鐙镫 鐠镨 鐦锎 鐫镌 鐮镰 鐲镯 "
    "鐳镭 鐶镮 鐸铎 鐺铛 鐿镱 針针 釘钉 釦扣 釩钒 釵钗 釹钕 釺钎",
    # General Prose, Verbs, Adjectives, Time, Quantities & Common Hanzi
    "為为 爲为 於于 裏里 裡里 眾众 衆众 衛卫 衞卫 況况 沒没 夠够 後后 歷历 曆历 獲获 "
    "隻只 衹只 祇只 羣群 峯峰 値值 眞真 硏研 査查 邨村 個个 們们 偉伟 側侧 偵侦 傑杰 "
    "傘伞 傢家 傭佣 傷伤 傾倾 僅仅 僑侨 僕仆 僥侥 儀仪 儂侬 億亿 儉俭 儐傧 儔俦 儕侪 "
    "儘尽 優优 儷俪 儺傩 儻傥 儼俨 兒儿 兇凶 黨党 兩两 寫写 軍军 涼凉 凜凛 幾几 凱凯 "
    "芻刍 剛刚 別别 剮剐 剴剀 劑剂 剎刹 剝剥 剷铲 劇剧 劉刘 劊刽 劌刿 劍剑 勵励 勁劲 "
    "勞劳 勢势 勳勋 勗勖 勝胜 績绩 勦剿 勸劝 勻匀 匱匮 醫医 卻却 卹恤 廠厂 厲厉 壓压 "
    "厭厌 厙厍 廁厕 廂厢 廈厦 廚厨 廝厮 雙双 敘叙 疊叠 嘆叹 嘰叽 籲吁 嚇吓 呂吕 嗎吗 "
    "噸吨 聽听 吳吴 吶呐 嚨咙 嚀咛 嘯啸 嘸呒 噓嘘 嚕噜 噠哒 噥哝 噲哙 噴喷 噹当 嚐尝 "
    "嚙啮 囂嚣 嚥咽 嚦呖 嚮向 嚶嘤 囀啭 囁嗫 囅冁 囈呓 囉啰 囑嘱 囪囱 圍围 園园 圓圆 "
    "壟垄 壢坜 壩坝 壘垒 壙圹 壇坛 壯壮 壺壶 壼壸 夢梦 夥伙 夾夹 奮奋 獎奖 奧奥 奪夺 "
    "奩奁 婦妇 媽妈 媼媪 婁娄 婭娅 嬈娆 嬌娇 嬙嫱 嬝袅 嬪嫔 嬰婴 嬸婶 懶懒 懷怀 懸悬 "
    "懺忏 懼惧 懾慑 戀恋 戇戆 戔戋 戩戬 戰战 戲戏 擴扩 捫扪 掃扫 揚扬 擾扰 撫抚 摶抟 "
    "摳抠 掄抡 搶抢 拋抛 攏拢 揀拣 擁拥 攔拦 擰拧 擇择 掛挂 摯挚 攣挛 撾挝 撻挞 挾挟 "
    "撓挠 擋挡 撟挢 掙挣 擠挤 揮挥 撦扯 撈捞 撿捡 搗捣 捨舍 捲卷 採采 擄掳 摑掴 擲掷 "
    "撣掸 摻掺 摜掼 攬揽 撳揿 攙搀 擱搁 摟搂 攪搅 搆构 搤扼 搥捶 搧扇 搨拓 搵揾 摀捂 "
    "攝摄 擺摆 搖摇 擯摈 摺折 攖撄 撐撑 撲扑 擡抬 擣捣 舉举 擷撷 擻擞 擼撸 攆撵 攜携 "
    "攢攒 敵敌 斂敛 斃毙 斕斓 斬斩 晝昼 暈晕 暉晖 暢畅 暫暂 曄晔 曇昙 曉晓 曖暧 曠旷 "
    "曬晒 書书 朧胧 柵栅 梔栀 棟栋 棲栖 椏桠 楊杨 楓枫 楨桢 極极 榮荣 榿桤 槍枪 樣样 "
    "檣樯 檮梼 檳槟 檸柠 檻槛 櫓橹 櫚榈 櫛栉 櫝椟 櫞橼 櫟栎 櫥橱 櫨栌 櫪枥 櫬榇 櫳栊 "
    "櫸榉 櫻樱 欒栾 欖榄 欽钦 歟欤 歡欢 歲岁 歸归 歿殁 殘残 殞陨 殤殇 殫殚 殭僵 殮殓 "
    "殯殡 殲歼 殺杀 殼壳 毀毁 毆殴 毘毗 氈毡 氌氇 氫氢 氬氩 氾泛 汎泛 湯汤 溝沟 澤泽 "
    "灃沣 漚沤 瀝沥 淪沦 滄沧 溈沩 淚泪 瀘泸 濼泺 瀉泻 潑泼 涇泾 潔洁 淺浅 漿浆 澆浇 "
    "濁浊 澮浍 濟济 瀏浏 渾浑 滸浒 濃浓 潯浔 濤涛 澇涝 淶涞 漣涟 潿涠 渦涡 渙涣 滌涤 "
    "澗涧 漲涨 澀涩 澱淀 淵渊 淥渌 漬渍 瀆渎 漸渐 澠渑 漁渔 滲渗 溫温 濕湿 濺溅 漵溆 "
    "滿满 瀅滢 濫滥 灤滦 濱滨 灘滩 澦滪 灄滠 瀟潇 瀠潆 瀦潴 瀧泷 瀨濑 瀰弥 瀲潋 瀾澜 "
    "灑洒 烏乌 烴烃 無无 煉炼 煒炜 煙烟 煢茕 煥焕 煩烦 煬炀 熒荧 牘牍 牽牵 犖荦 犢犊 "
    "犧牺 狹狭 狽狈 猙狰 猶犹 猻狲 獪狯 獰狞 獵猎 獷犷 獸兽 獺獭 獻献 獼猕 玀猡 琺珐 "
    "琿珲 瑋玮 瑣琐 瑤瑶 瑩莹 瑪玛 瑯琅 璉琏 璵瑒 璽玺 璿璇 瓏珑 瓔璎 瓚瓒 甌瓯 甕瓮 "
    "甦苏 畝亩 畢毕 畫画 疇畴 痙痉 痠酸 痳淋 癡痴 癉瘅 瘞瘗 瘡疮 瘧疟 瘺瘘 療疗 癆痨 "
    "癇痫 癘疠 癟瘪 癢痒 癤疖 癥症 癧疬 癩癞 癬癣 癭瘿 癮瘾 癰痈 癱瘫 癲癫 皚皑 皰疱 "
    "皸皲 皺皱 盃杯 盜盗 盞盏 盡尽 盪荡 矚瞩 矯矫 硃朱 硨砗 硤硖 硭芒 硯砚 碩硕 碭砀 "
    "碸砜 確确 磧碛 磯矶 礄硚 礎础 礙碍 礦矿 礪砺 礫砾 礬矾 礮炮 祿禄 禍祸 禎祯 禕祎 "
    "禪禅 禮礼 禰祢 禱祷 禿秃 稱称 穢秽 穠秾 穡穑 穫获 窩窝 窪洼 窮穷 窯窑 窶窭 窺窥 "
    "竅窍 竇窦 競竞 筆笔 筍笋 筧笕 筴策 筦管 簡简 箋笺 箏筝 簞箪 築筑 篋箧 篤笃 篩筛 "
    "篳筚 簀箦 簍篓 簑蓑 簣篑 簫箫 簷檐 簾帘 籃篮 籐藤 籜箨 籟籁 籠笼 籪簖 籬篱 籮箩 "
    "糝糁 糞粪 糧粮 糰团 糲粝 糴籴 糶粜 紂纣 紆纡 紇纥 紈纨 紉纫 紋纹 納纳 紓纾 純纯 "
    "紕纰 紖纼 紗纱 紘纮 紙纸 紜纭 紝纴 紡纺 紬绸 紮扎 紱绂 紲绁 紳绅 紵纻 紹绍 紺绀 "
    "紼绋 紿绐 絀绌 絃弦 絆绊 絎绗 絛绦 絞绞 絢绚 給给 絨绒 絲丝 絳绛 絹绢 綁绑 綃绡 "
    "綆绠 綈绨 綉绣 綌绤 綏绥 綑捆 綜综 綞缍 綠绿 綢绸 綣绻 綬绶 綯绚 綰绾 綱纲 綹绺 "
    "綺绮 綻绽 綽绰 綾绫 綿绵 緇缁 緋绯 緒绪 緓绬 緔绱 緗缃 緘缄 緙缂 緝缉 緞缎 締缔 "
    "緡缗 緣缘 緦缌 編编 緬缅 緯纬 緱缑 緲缈 練练 緶缏 緹缇 緻致 縈萦 縉缙 縊缢 縋缒 "
    "縐绉 縑缣 縕缊 縗缞 縛缚 縝缜 縞缟 縟缛 縣县 縧绦 縫缝 縭缡 縱纵 縲缧 縴纤 縵缦 "
    "縶絷 縷缕 縹缥 繃绷 繅缫 繆缪 繈襁 繕缮 繚缭 繞绕 繡绣 繢缋 繩绳 繪绘 繭茧 繮缰 "
    "繯缳 繰缲 繹绎 繼继 繽缤 繾缱 纈缬 纊纩 續续 纍累 纏缠 纓缨 纔才 纖纤 纜缆 缽钵 "
    "罌罂 罎坛 羅罗 罷罢 羈羁 羋芈 羨羡 習习 翹翘 耮耢 耬耧 恥耻 聾聋 職职 聹聍 聖圣 "
    "聞闻 聰聪 聲声 聳耸 聵聩 聶聂 肅肃 膚肤 膠胶 膩腻 膽胆 膾脍 膿脓 臉脸 臘腊 臚胪 "
    "臟脏 臠脔 臥卧 臨临 與与 舖铺 舘馆 艙舱 艤舾 艦舰 艫舻 艱艰 豔艳 苧苎 茲兹 荊荆 "
    "莊庄 莖茎 莢荚 莧苋 菴庵 菸烟 萇苌 萊莱 萬万 萵莴 葉叶 葒荭 葦苇 蔥葱 葷荤 蔣蒋 "
    "蒐搜 蒔莳 蒞莅 蓀荪 蓆席 藍蓝 薊蓟 蓧莜 蓮莲 蓯苁 蓴莼 蓽荜 蔔卜 蔘参 蔞蒌 蔦茑 "
    "蔭荫 薔蔷 蕁荨 藺蔺 蕩荡 蕪芜 蕭萧 蕷蓣 薀蕰 薈荟 薌芗 薑姜 薦荐 薩萨 薺荠 藝艺 "
    "藥药 藪薮 藭芎 藹蔼 蘆芦 蘊蕴 蘋苹 蘚藓 蘄蕲 蘭兰 蘿萝 虜虏 虯虬 蛺蛱 蛻蜕 蜆蚬 "
    "蝕蚀 蝟猬 蝦虾 蝨虱 蝸蜗 螄蛳 螞蚂 螢萤 螻蝼 蟄蛰 蟈蝈 蟎螨 蟣虮 蟬蝉 蟯蛲 蟲虫 "
    "蟶蛏 蟻蚁 蠅蝇 蠆虿 蠍蝎 蠐蛴 蠑蝾 蠔蚝 蠟蜡 蠣蛎 蠱蛊 蠶蚕 蠻蛮 術术 襪袜 袞衮 "
    "袪祛 襲袭 裝装 襠裆 褌裈 褘袆 褲裤 褳裢 褸褛 褻亵 襖袄 襤褴 襯衬 見见 覓觅 覘觇 "
    "覺觉 覬觊 覡觋 覦觎 親亲 覷觑 覽览 覲觐 觀观 觴觞 豬猪 貍狸 貓猫 趙赵 趕赶 趨趋 "
    "趲趱 蹌跄 跡迹 踐践 蹺跷 蹕跸 躚跹 躋跻 躑踯 踴踊 踰逾 蹟迹 蹠跖 蹣蹒 躕蹰 躍跃 "
    "躒跞 躓踬 躙躏 躡蹑 躥蹿 躦躜 躪躏 軀躯 車车 軋轧 軌轨 軒轩 軔轫 軛轭 軫轸 軸轴 "
    "軹轵 軺轺 軻轲 軼轶 軾轼 較较 輅辂 輇辁 輒辄 輓挽 輔辅 輕轻 輛辆 輜辎 輝辉 輞辋 "
    "輟辍 輥辊 輦辇 輩辈 輪轮 輯辑 輳辏 輸输 輻辐 輾辗 輿舆 轀辒 轂毂 轅辕 轆辘 轍辙 "
    "轎轿 轔辚 轟轰 轡辔 轢轹 轤轳 辭辞 辮辫 邊边 這这 遠远 適适 選选 遜逊 遞递 逕径 "
    "週周 遊游 遙遥 遝沓 遡溯 遯遁 遶绕 遺遗 邁迈 邇迩 邏逻 鄧邓 鄔邬 鄒邹 鄴邺 鄰邻 "
    "鄲郸 鄉乡 鄖郧 鄭郑 鄶郐 鄺邝 酈郦 醞酝 醬酱 釀酿 醃腌 醜丑 醡榨 醣糖 釁衅 釋释 "
    "釐厘 閎闳 間间 閔闵 閡阂 閣阁 閤合 閨闺 閫阃 閬阆 閭闾 閶阊 閹阉 閻阎 閼阏 閽阍 "
    "閿阌 闃阒 闆板 闇暗 闈闱 闊阔 闋阕 闌阑 闍阇 闐阗 闑阓 闒阘 闓闿 闔阖 闕阙 闖闯 "
    "闞阚 闠阓 闡阐 闢辟 闥闼 陽阳 陰阴 陣阵 階阶 隨随 隱隐 隸隶 雋隽 難难 雛雏 雖虽 "
    "雞鸡 靈灵 霑沾 霧雾 靄霭 霽霁 靂雳 靚靓 靜静 靦腼 靨靥 鞏巩 鞦秋 韃鞑 韆秋 韉鞯 "
    "韋韦 韌韧 韍韨 韓韩 韙韪 韜韬 韞韫 韻韵 頂顶 頃顷 頇顸 順顺 須须 頊顼 頌颂 頏颃 "
    "頑顽 頓顿 頗颇 頜颌 頡颉 頤颐 頦颏 頰颊 頷颔 頸颈 頹颓 顆颗 題题 顎颚 顏颜 頲颋 "
    "顒颙 顓颛 願愿 顙颡 顛颠 顥颢 顧顾 顫颤 顯显 顰颦 顱颅 顳颞 顴颧 颺飏 颻飖 颼飕 "
    "飄飘 飆飙 飈飙 飛飞 飢饥 飩饨 飪饪 飫饫 飭饬 飯饭 飲饮 飴饴 飼饲 飽饱 飾饰 餃饺 "
    "餅饼 餉饷 養养 餌饵 餒馁 餓饿 餛馄 餞饯 餡馅 館馆 餬糊 饋馈 餾馏 饉馑 饅馒 饊馓 "
    "饌馔 饑饥 饒饶 饗飨 饜餍 饞馋 馬马 馭驭 馮冯 馱驮 馳驰 馴驯 駐驻 駑驽 駒驹 駔驵 "
    "駕驾 駘骀 駙驸 駛驶 駝驼 駟驷 罵骂 駢骈 駰骃 駱骆 駸骎 駿骏 騁骋 騂骍 騅骓 騌鬃 "
    "騎骑 騏骐 騖骛 騙骗 騤骙 騫骞 騭骘 騮骝 騶驺 騷骚 騸骟 騾骡 驀蓦 驁骜 驂骖 驃骠 "
    "驄骢 驊骅 驌骕 驍骁 驏骣 驕骄 驚惊 驛驿 驟骤 驢驴 驤骧 驥骥 驦骦 驪骊 骯肮 髏髅 "
    "髖髋 髕髌 髮发 鬚须 鬢鬓 鬥斗 鬧闹 鬨哄 鬩阋 鬮阄 鬱郁 魎魉 魘魇 魚鱼 魴鲂 魷鱿 "
    "魺鲄 鮑鲍 鮒鲋 鮓鲊 鮐鲐 鮭鲑 鮚鲒 鮪鲔 鮫鲛 鮮鲜 鮞鲕 鯀鲧 鯇鲩 鯉鲤 鯊鲨 鯔鲻 "
    "鯖鲭 鯛鲷 鯡鲱 鯤鲲 鯧鲳 鯨鲸 鯢鲵 鯰鲇 鯽鲫 鰈鲽 鰉鳇 鰍鳅 鰐鳄 鰭鳍 鰨鳎 鰥鳏 "
    "鰩鳐 鰱鲢 鰲鳌 鰳鳓 鰵鳘 鰷鲦 鰹鲣 鰻鳗 鰾鳔 鱂鳉 鱅鳙 鱈鳕 鱉鳖 鱒鳟 鱔鳝 鱗鳞 "
    "鱘鲟 鱟鲎 鱠脍 鱣鳣 鱤鳡 鱧鳢 鱨鲿 鱭鲚 鱷鳄 鱸鲈 鱺鲡 鳥鸟 鳧凫 鳩鸠 鳳凤 鳴鸣 "
    "鳶鸢 鴆鸩 鴇鸨 鴉鸦 鴒鸰 鴕鸵 鴛鸳 鴟鸱 鴣鸪 鴦鸯 鴨鸭 鴿鸽 鵑鹃 鵒鹆 鵓鹁 鵜鹈 "
    "鵝鹅 鵠鹄 鵡鹉 鵪鹌 鵬鹏 鵯鹎 鵲鹊 鶉鹑 鶘鹕 鶚鹗 鶩骛 鶯莺 鶴鹤 鶼鹣 鷓鹧 鷗鸥 "
    "鷙鸷 鷚鹨 鷦鹪 鷲鹫 鷯鹩 鷹鹰 鷺鹭 鸕鸬 鸚鹦 鸛鹳 鸞鸾 鹵卤 鹹咸 鹼碱 鹽盐 "
    "麗丽 麥麦 麩麸 麴曲 麵面 麼么 黌黉 黷黩 黽黾 鼇鳌 鼉鼍 齊齐 齋斋 齎赍 齏齑 齒齿 "
    "齔龀 齟龃 齡龄 齣出 齦龈 齧啮 齪龊 齬龉 齲龋 齶腭 齷龌 龐庞 龔龚 龕龛 龜龟",
)


def _build_cjk_variant_table() -> dict[int, int]:
    mapping: dict[str, str] = {}
    for block in _TRAD_TO_SIMP_PAIRS:
        for pair in block.split():
            if len(pair) == 2 and pair[0] != pair[1]:
                mapping[pair[0]] = pair[1]
    return str.maketrans(mapping)


_CJK_VARIANT_TABLE: dict[int, int] = _build_cjk_variant_table()
TRADITIONAL_TO_SIMPLIFIED_COUNT: int = len(_CJK_VARIANT_TABLE)

# ---------------------------------------------------------------------------
# 2. CJK Whitespace & Canonical Key Normalization
# ---------------------------------------------------------------------------

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\ufeff]")
_CJK_CHAR_CLASS = r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_CJK_RE = re.compile(f"[{_CJK_CHAR_CLASS}]")
_CJK_ADJACENT_SPACE_RE = re.compile(
    rf"\s+(?=[{_CJK_CHAR_CLASS}])|(?<=[{_CJK_CHAR_CLASS}])\s+"
)
_WHITESPACE_RE = re.compile(r"\s+")

_INTERNAL_BRACKET_TABLE = str.maketrans(
    {
        "【": "[",
        "】": "]",
        "〔": "[",
        "〕": "]",
        "〖": "[",
        "〗": "]",
    }
)

_EDGE_PUNCT_CHARS = "'\"`“”‘’「」『』《》〈〉,.;:!?，。；：！？·•"
_MATCHING_BRACKETS: dict[str, str] = {
    "(": ")",
    "[": "]",
    "{": "}",
    "【": "】",
    "〔": "〕",
    "〖": "〗",
}
_CLOSING_TO_OPENING: dict[str, str] = {v: k for k, v in _MATCHING_BRACKETS.items()}


def fold_cjk_variants(text: str) -> str:
    """Normalize Unicode via NFKC and deterministically fold Traditional/HK Hanzi to Simplified."""
    if not text:
        return ""
    return unicodedata.normalize("NFKC", text).translate(_CJK_VARIANT_TABLE)


def _wraps_entire_string(text: str, open_ch: str, close_ch: str) -> bool:
    """Return True if text[0] == open_ch and its matching close_ch is at text[-1]."""
    if len(text) < 2 or text[0] != open_ch or text[-1] != close_ch:
        return False
    depth = 0
    for idx, ch in enumerate(text):
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return idx == len(text) - 1
    return False


def _strip_surrounding_quotes_and_brackets(text: str) -> str:
    """Strip surrounding quotes/punctuation and outer wrapping or stray brackets."""
    s = text.strip()
    changed = True
    while s and changed:
        changed = False
        stripped = s.strip(_EDGE_PUNCT_CHARS).strip()
        if stripped != s:
            s = stripped
            changed = True
            if not s:
                break
        open_ch = s[0]
        if open_ch in _MATCHING_BRACKETS:
            close_ch = _MATCHING_BRACKETS[open_ch]
            if _wraps_entire_string(s, open_ch, close_ch):
                s = s[1:-1].strip()
                changed = True
                continue
            if close_ch not in s[1:]:
                s = s[1:].strip()
                changed = True
                continue
        close_ch = s[-1]
        if close_ch in _CLOSING_TO_OPENING:
            matching_open = _CLOSING_TO_OPENING[close_ch]
            if matching_open not in s[:-1]:
                s = s[:-1].strip()
                changed = True
    return s


def canonicalize_entity_key(name: str) -> str:
    """Canonicalize an entity name into a deterministic cross-document lookup key.

    Applies NFKC normalization, Traditional/HK -> Simplified CJK folding, lowercase,
    fullwidth/halfwidth bracket normalization, outer quote/punctuation stripping, and
    collapses all whitespace adjacent to or between CJK characters (fixing PDF layout
    splits such as ``"2025年報及 賬目"`` -> ``"2025年报及账目"``).
    """
    if not name:
        return ""
    cleaned = _ZERO_WIDTH_RE.sub("", name)
    folded = fold_cjk_variants(cleaned).lower()
    stripped = _strip_surrounding_quotes_and_brackets(folded)
    if not stripped:
        return ""
    bracket_norm = stripped.translate(_INTERNAL_BRACKET_TABLE)
    ws_collapsed = _WHITESPACE_RE.sub(" ", bracket_norm).strip()
    return _CJK_ADJACENT_SPACE_RE.sub("", ws_collapsed)


# ---------------------------------------------------------------------------
# 3. Alias / Corporate-Suffix Stemming & Bilingual Institution Equivalence
# ---------------------------------------------------------------------------

_ZH_CORP_SUFFIXES: tuple[str, ...] = (
    "集团股份有限公司",
    "集团有限公司",
    "股份有限公司",
    "有限责任公司",
    "有限公司",
    "(集团)",
    "集团",
)

_EN_CORP_SUFFIX_RE = re.compile(
    r"(?:[\s,]+)"
    r"(?:public\s+limited\s+company|company\s+limited|co\.?,?\s*ltd\.?|"
    r"incorporated|corporation|limited|ltd\.?|plc\.?|inc\.?|corp\.?|"
    r"l\.l\.c\.?|llc|llp|gmbh|s\.a\.?|n\.v\.?)\.?$"
)

_STANDARD_CODE_RE = re.compile(
    r"^(hkfrs|hkas|ifrs|ias|basel)\s*(\d+(?:\.\d+)?|iii|ii|iv|i)$"
)

# High-precision bilingual equivalence groups for major financial institutions & regulations.
# Only unambiguous legal names and official acronyms are grouped (e.g. HBAP / HSBC HK <->
# 香港上海汇丰银行, kept strictly separate from HSBC Holdings plc / 汇丰控股).
_KNOWN_EQUIVALENCE_GROUPS: tuple[frozenset[str], ...] = (
    frozenset(
        {
            "香港上海汇丰银行",
            "香港上海汇丰银行有限公司",
            "the hongkong and shanghai banking corporation",
            "the hongkong and shanghai banking corporation limited",
            "hongkong and shanghai banking corporation",
            "hongkong and shanghai banking",
            "hbap",
            "hsbc hk",
            "hsbc hong kong",
        }
    ),
    frozenset(
        {
            "汇丰控股",
            "汇丰控股有限公司",
            "hsbc holdings",
            "hsbc holdings plc",
        }
    ),
    frozenset(
        {
            "恒生银行",
            "恒生银行有限公司",
            "hang seng bank",
            "hang seng bank limited",
        }
    ),
    frozenset(
        {
            "中国银行(香港)",
            "中国银行(香港)有限公司",
            "中银香港",
            "中银香港(控股)",
            "bank of china (hong kong)",
            "bank of china (hong kong) limited",
            "bochk",
        }
    ),
    frozenset(
        {
            "渣打银行(香港)",
            "渣打银行(香港)有限公司",
            "standard chartered bank (hong kong)",
            "standard chartered bank (hong kong) limited",
        }
    ),
    frozenset(
        {
            "东亚银行",
            "东亚银行有限公司",
            "the bank of east asia",
            "bank of east asia",
        }
    ),
    frozenset(
        {
            "香港金融管理局",
            "金管局",
            "hong kong monetary authority",
            "hkma",
        }
    ),
    frozenset(
        {
            "证券及期货事务监察委员会",
            "香港证券及期货事务监察委员会",
            "香港证监会",
            "securities and futures commission",
            "sfc",
        }
    ),
    frozenset(
        {
            "香港交易及结算所",
            "香港交易及结算所有限公司",
            "港交所",
            "hong kong exchanges and clearing",
            "hong kong exchanges and clearing limited",
            "hkex",
        }
    ),
    frozenset(
        {
            "香港会计师公会",
            "hong kong institute of certified public accountants",
            "hkicpa",
        }
    ),
    frozenset(
        {
            "巴塞尔银行监管委员会",
            "basel committee on banking supervision",
            "bcbs",
        }
    ),
    frozenset(
        {
            "银行业条例",
            "香港银行业条例",
            "banking ordinance",
        }
    ),
    frozenset(
        {
            "银行业(资本)规则",
            "banking (capital) rules",
        }
    ),
    frozenset(
        {
            "银行业(公开披露)规则",
            "banking (disclosure) rules",
        }
    ),
    frozenset(
        {
            "银行业(流动性)规则",
            "banking (liquidity) rules",
        }
    ),
)


def _is_valid_corporate_stem(stem: str) -> bool:
    """Require >= 4 CJK characters or >= 5 ASCII letters in remaining corporate stem."""
    cjk_count = len(_CJK_RE.findall(stem))
    if cjk_count >= 4:
        return True
    ascii_letters = sum(1 for ch in stem if ch.isascii() and ch.isalpha())
    return ascii_letters >= 5


def _derive_stems_for_key(canon: str) -> set[str]:
    """Produce conservative corporate-suffix and standard-code stems for one canonical key."""
    if not canon:
        return set()
    stems: set[str] = {canon}

    # Standard code spacing normalization (e.g. "hkfrs 18" <-> "hkfrs18")
    std_match = _STANDARD_CODE_RE.match(canon)
    if std_match:
        prefix, code = std_match.group(1), std_match.group(2)
        stems.add(f"{prefix} {code}")
        stems.add(f"{prefix}{code}")

    # Iterative Chinese corporate suffix stripping
    cur_zh = canon
    progressed = True
    while progressed:
        progressed = False
        for suffix in _ZH_CORP_SUFFIXES:
            if cur_zh.endswith(suffix):
                candidate = _strip_surrounding_quotes_and_brackets(cur_zh[: -len(suffix)])
                if candidate and _is_valid_corporate_stem(candidate):
                    stems.add(candidate)
                    cur_zh = candidate
                    progressed = True
                    break

    # Iterative English corporate suffix + leading "the " stripping
    cur_en = canon
    while True:
        new_en = _EN_CORP_SUFFIX_RE.sub("", cur_en).strip(" ,.")
        if new_en != cur_en and new_en and _is_valid_corporate_stem(new_en):
            stems.add(new_en)
            cur_en = new_en
        else:
            break

    for candidate in list(stems):
        if candidate.startswith("the "):
            without_the = candidate[4:].strip()
            if without_the and _is_valid_corporate_stem(without_the):
                stems.add(without_the)

    return stems


def entity_stem_keys(name: str, aliases: list[str] | None = None) -> set[str]:
    """Return canonical keys, conservative corporate-suffix stems, and known bilingual aliases."""
    keys: set[str] = set()
    raw_values = [name, *(aliases or [])]
    for raw in raw_values:
        if not raw:
            continue
        canon = canonicalize_entity_key(raw)
        if canon:
            keys.update(_derive_stems_for_key(canon))

    if not keys:
        return keys

    for group in _KNOWN_EQUIVALENCE_GROUPS:
        if keys & group:
            keys.update(group)

    return keys


# ---------------------------------------------------------------------------
# 4. Ontology Type Compatibility & Promotion Rules
# ---------------------------------------------------------------------------

_CANONICAL_TYPE_NAMES: dict[str, str] = {
    "concept": "Concept",
    "organization": "Organization",
    "regulation": "Regulation",
    "service": "Service",
    "datastore": "DataStore",
    "technology": "Technology",
    "financialreport": "FinancialReport",
    "product": "Product",
    "person": "Person",
    "event": "Event",
    "claim": "Claim",
    "document": "Document",
    "metric": "Metric",
}

_TECH_SUBTYPES: frozenset[str] = frozenset({"Service", "DataStore"})


def _normalize_type_name(entity_type: str) -> str:
    cleaned = (entity_type or "").strip()
    if not cleaned:
        return "Concept"
    return _CANONICAL_TYPE_NAMES.get(cleaned.lower(), cleaned)


def are_types_compatible(type_a: str, type_b: str) -> bool:
    """Return True if two ontology entity types can represent the same real-world entity.

    - ``"Concept"`` acts as a wildcard base type compatible with any domain type.
    - ``"Technology"`` is compatible with ``"Service"`` and ``"DataStore"``.
    - Distinct concrete types (e.g. ``Person`` vs ``Regulation``, ``Organization`` vs
      ``DataStore``, ``Service`` vs ``DataStore``) are incompatible.
    """
    norm_a = _normalize_type_name(type_a)
    norm_b = _normalize_type_name(type_b)
    if norm_a.lower() == norm_b.lower():
        return True
    if norm_a == "Concept" or norm_b == "Concept":
        return True
    pair = {norm_a, norm_b}
    return "Technology" in pair and bool(pair & _TECH_SUBTYPES)


def preferred_entity_type(type_a: str, type_b: str) -> str:
    """Return the promoted (more specific) ontology entity type for two compatible types."""
    norm_a = _normalize_type_name(type_a)
    norm_b = _normalize_type_name(type_b)
    if norm_a.lower() == norm_b.lower():
        return norm_a
    if norm_a == "Concept":
        return norm_b
    if norm_b == "Concept":
        return norm_a
    if norm_a == "Technology" and norm_b in _TECH_SUBTYPES:
        return norm_b
    if norm_b == "Technology" and norm_a in _TECH_SUBTYPES:
        return norm_a
    return norm_a


def _type_match_priority(incoming_type: str, candidate_type: str) -> int:
    """Rank type match specificity: exact match (2) > Technology subtype (1) > Concept (0)."""
    norm_in = _normalize_type_name(incoming_type)
    norm_cand = _normalize_type_name(candidate_type)
    if norm_in.lower() == norm_cand.lower():
        return 2
    if norm_in != "Concept" and norm_cand != "Concept":
        return 1
    return 0


# ---------------------------------------------------------------------------
# 5. Numeric / Year / Quarter / Version & Antonym Conflict Guards
# ---------------------------------------------------------------------------

_ZH_DIGIT_MAP: dict[str, int] = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_ZH_UNIT_MAP: dict[str, int] = {
    "十": 10,
    "百": 100,
    "千": 1000,
}


def _parse_zh_int(token: str) -> str:
    """Convert a Chinese numeral token (e.g. '十八' -> '18', '三' -> '3') to digit string."""
    if not token:
        return token
    if token.isdigit():
        return str(int(token))
    if token == "首":
        return "1"
    if token == "次":
        return "2"
    if all(ch in _ZH_DIGIT_MAP for ch in token):
        return "".join(str(_ZH_DIGIT_MAP[ch]) for ch in token)

    total = 0
    current = 0
    for ch in token:
        if ch in _ZH_DIGIT_MAP:
            current = _ZH_DIGIT_MAP[ch]
        elif ch in _ZH_UNIT_MAP:
            unit = _ZH_UNIT_MAP[ch]
            if current == 0:
                current = 1
            total += current * unit
            current = 0
        else:
            return token
    total += current
    return str(total)


_ZH_ORDINAL_RE = re.compile(r"第([零〇一二两三四五六七八九十百千]+)")
_ZH_UNIT_NUM_RE = re.compile(
    r"([一二两三四五六七八九十]+)(?=期|阶段|支柱|级|季度|季|版|月|年|号|条|章|节|批)"
)
_ZH_FIRST_SECOND_RE = re.compile(r"([首次])(?=季|季度|期|批)")

_QUARTER_RE = re.compile(r"(?:\bq([1-4])\b|\b([1-4])q\b|第?([1-4])季(?:度)?)")
_HALF_YEAR_RE = re.compile(r"(?:\bh([12])\b|\b([12])h\b)")
_PILLAR_RE = re.compile(r"(?:\bpillar\s*(\d+)\b|第?(\d+)支柱)")
_TIER_RE = re.compile(r"(?:\btier\s*(\d+)\b|(\d+)级)")
_VERSION_RE = re.compile(
    r"(?:(?:^|(?<=[^a-z]))v(?:er(?:sion)?)?\.?\s*(\d+(?:\.\d+)*)|第?(\d+)版)"
)
_ROMAN_STANDALONE_RE = re.compile(r"\b(ii|iii|iv|vi|vii|viii|ix)\b")
_ROMAN_CONTEXT_RE = re.compile(
    r"(?:\b(?:phase|tier|pillar|level|stage|part|basel)|协议|阶段)\s*(i|v|x)\b"
)
_NUMBER_TOKEN_RE = re.compile(r"\d+(?:\.\d+)*")

_INTERIM_RE = re.compile(r"(?:中期|半年|\binterim\b|half[- ]year|semi[- ]annual)")
_QUARTERLY_WORD_RE = re.compile(r"(?:季报|季度|\bquarterly\b)")
_ANNUAL_RE = re.compile(r"(?:年报|年度|全年|\bannual\b)")

_ANTONYM_PAIRS: tuple[tuple[str, str], ...] = (
    ("应收", "应付"),
    ("流入", "流出"),
    ("上限", "下限"),
    ("最高", "最低"),
    ("最大", "最小"),
    ("上半年", "下半年"),
    ("前端", "后端"),
    ("线上", "线下"),
    ("买方", "卖方"),
    ("进口", "出口"),
    ("母公司", "子公司"),
    ("inbound", "outbound"),
    ("upstream", "downstream"),
    ("receivable", "payable"),
    ("maximum", "minimum"),
)


def _normalize_number_str(num_str: str) -> str:
    if "." in num_str:
        parts = num_str.split(".")
        parts[0] = str(int(parts[0])) if parts[0].isdigit() else parts[0]
        return ".".join(parts)
    return str(int(num_str)) if num_str.isdigit() else num_str


def _numeric_period_signature(name: str) -> tuple[Counter[str], frozenset[str]]:
    """Extract normalized numeric multiset and period/ordinal qualifier tags."""
    canon = canonicalize_entity_key(name)
    if not canon:
        return Counter(), frozenset()

    tags: set[str] = set()
    if "上半年" in canon:
        tags.add("half:1")
    if "下半年" in canon:
        tags.add("half:2")

    working = _ZH_ORDINAL_RE.sub(lambda m: f"第{_parse_zh_int(m.group(1))}", canon)
    working = _ZH_FIRST_SECOND_RE.sub(lambda m: _parse_zh_int(m.group(1)), working)
    working = _ZH_UNIT_NUM_RE.sub(lambda m: _parse_zh_int(m.group(1)), working)

    for m in _QUARTER_RE.finditer(working):
        q = m.group(1) or m.group(2) or m.group(3)
        if q:
            tags.add(f"quarter:{q}")

    for m in _HALF_YEAR_RE.finditer(working):
        h = m.group(1) or m.group(2)
        if h:
            tags.add(f"half:{h}")

    for m in _PILLAR_RE.finditer(working):
        p = m.group(1) or m.group(2)
        if p:
            tags.add(f"pillar:{_normalize_number_str(p)}")

    for m in _TIER_RE.finditer(working):
        t = m.group(1) or m.group(2)
        if t:
            tags.add(f"tier:{_normalize_number_str(t)}")

    for m in _VERSION_RE.finditer(working):
        v = m.group(1) or m.group(2)
        if v:
            tags.add(f"ver:{_normalize_number_str(v)}")

    for m in _ROMAN_STANDALONE_RE.finditer(working):
        tags.add(f"roman:{m.group(1)}")
    for m in _ROMAN_CONTEXT_RE.finditer(working):
        tags.add(f"roman:{m.group(1)}")

    has_specific_quarter = any(t.startswith("quarter:") for t in tags)
    has_specific_half = any(t.startswith("half:") for t in tags)
    if _INTERIM_RE.search(working) and not has_specific_half:
        tags.add("period:interim")
    elif _QUARTERLY_WORD_RE.search(working) and not has_specific_quarter:
        tags.add("period:quarterly")
    elif (
        _ANNUAL_RE.search(working)
        and not _INTERIM_RE.search(working)
        and not has_specific_quarter
        and not has_specific_half
    ):
        tags.add("period:annual")

    nums: Counter[str] = Counter(
        _normalize_number_str(tok) for tok in _NUMBER_TOKEN_RE.findall(working)
    )
    return nums, frozenset(tags)


def has_numeric_period_conflict(name_a: str, name_b: str) -> bool:
    """Return True if two entity names differ in numbers, years, quarters, tiers, or versions."""
    sig_a = _numeric_period_signature(name_a)
    sig_b = _numeric_period_signature(name_b)
    return sig_a != sig_b


def _has_antonym_conflict(canon_a: str, canon_b: str) -> bool:
    """Prevent merging directional/financial antonym pairs (e.g. 应收账款 vs 应付账款)."""
    for left, right in _ANTONYM_PAIRS:
        a_has_left = left in canon_a and right not in canon_a
        a_has_right = right in canon_a and left not in canon_a
        b_has_left = left in canon_b and right not in canon_b
        b_has_right = right in canon_b and left not in canon_b
        if (a_has_left and b_has_right) or (a_has_right and b_has_left):
            return True
    return False


# ---------------------------------------------------------------------------
# 6. Similarity Metrics (Character 2/3-gram Dice & Vector Cosine)
# ---------------------------------------------------------------------------


def _ngram_dice(a: str, b: str, n: int) -> float:
    if len(a) < n or len(b) < n:
        return 1.0 if a == b else 0.0
    counts_a = Counter(a[i : i + n] for i in range(len(a) - n + 1))
    counts_b = Counter(b[i : i + n] for i in range(len(b) - n + 1))
    overlap = sum((counts_a & counts_b).values())
    total = sum(counts_a.values()) + sum(counts_b.values())
    return (2.0 * overlap / total) if total else 0.0


def character_ngram_similarity(name_a: str, name_b: str) -> float:
    """Compute weighted character 2-gram / 3-gram Sørensen–Dice similarity on canonical keys."""
    canon_a = canonicalize_entity_key(name_a)
    canon_b = canonicalize_entity_key(name_b)
    if not canon_a or not canon_b:
        return 0.0
    if canon_a == canon_b:
        return 1.0
    dice_2 = _ngram_dice(canon_a, canon_b, 2)
    dice_3 = _ngram_dice(canon_a, canon_b, 3)
    return 0.65 * dice_2 + 0.35 * dice_3


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity between two dense embedding vectors."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    norm_a = math.sqrt(math.sumprod(vec_a, vec_a))
    norm_b = math.sqrt(math.sumprod(vec_b, vec_b))
    if norm_a <= 1e-12 or norm_b <= 1e-12:
        return 0.0
    sim = math.sumprod(vec_a, vec_b) / (norm_a * norm_b)
    return max(-1.0, min(1.0, sim))


def _lookup_entity_vector(
    entity: EntityInstance,
    candidate_vectors: dict[str, list[float]] | None,
) -> list[float] | None:
    if not candidate_vectors:
        return None
    if entity.id in candidate_vectors:
        return candidate_vectors[entity.id]
    if entity.canonical_key and entity.canonical_key in candidate_vectors:
        return candidate_vectors[entity.canonical_key]
    if entity.name in candidate_vectors:
        return candidate_vectors[entity.name]
    return None


# ---------------------------------------------------------------------------
# 7. Multi-Tier Cross-Document Entity Resolution
# ---------------------------------------------------------------------------


def _same_scope(a: EntityInstance, b: EntityInstance) -> bool:
    return (a.scope or "global").strip() == (b.scope or "global").strip()


def _direct_canonical_keys(entity: EntityInstance) -> set[str]:
    keys = {canonicalize_entity_key(entity.name)}
    if entity.canonical_key:
        keys.add(canonicalize_entity_key(entity.canonical_key))
    for alias in entity.aliases:
        keys.add(canonicalize_entity_key(alias))
    keys.discard("")
    return keys


def resolve_matching_entity(
    incoming: EntityInstance,
    candidates: list[EntityInstance],
    *,
    incoming_vector: list[float] | None = None,
    candidate_vectors: dict[str, list[float]] | None = None,
    fuzzy_threshold: float = 0.88,
    vector_threshold: float = 0.91,
) -> EntityInstance | None:
    """Resolve ``incoming`` against ``candidates`` across 4 progressive matching tiers.

    - Tier 1: Exact ``canonicalize_entity_key(incoming.name)`` match with compatible type
      (preferring exact type match over wildcard ``Concept``).
    - Tier 2: ``entity_stem_keys`` intersection (aliases, corporate-suffix stems, and
      known bilingual institution/standard acronyms) with compatible type.
    - Tier 3: Character 2-gram/3-gram Dice similarity >= ``fuzzy_threshold`` (for canonical
      names >= 5 chars, strictly guarded against numeric/year/quarter/version conflicts).
    - Tier 4: Optional embedding cosine similarity >= ``vector_threshold`` when vectors are
      supplied, also subject to strict numeric/year/quarter/version & antonym guards.
    """
    incoming_canon = canonicalize_entity_key(incoming.name)
    if not incoming_canon or not candidates:
        return None

    compatible: list[tuple[int, EntityInstance, str, int]] = []
    for idx, cand in enumerate(candidates):
        if not _same_scope(incoming, cand):
            continue
        if not are_types_compatible(incoming.entity_type, cand.entity_type):
            continue
        cand_canon = canonicalize_entity_key(cand.name) or canonicalize_entity_key(
            cand.canonical_key
        )
        if not cand_canon:
            continue
        prio = _type_match_priority(incoming.entity_type, cand.entity_type)
        compatible.append((idx, cand, cand_canon, prio))

    if not compatible:
        return None

    # Tier 1: Exact canonical primary key match
    tier1_matches = [
        (prio, -idx, cand)
        for idx, cand, cand_canon, prio in compatible
        if cand_canon == incoming_canon
        or (
            cand.canonical_key
            and canonicalize_entity_key(cand.canonical_key) == incoming_canon
        )
    ]
    if tier1_matches:
        tier1_matches.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return tier1_matches[0][2]

    # Tier 2: Alias + corporate-suffix stem + curated bilingual acronym intersection
    incoming_stems = entity_stem_keys(incoming.name, incoming.aliases)
    incoming_direct = _direct_canonical_keys(incoming)
    tier2_matches: list[tuple[int, int, int, EntityInstance]] = []
    for idx, cand, _cand_canon, prio in compatible:
        cand_stems = entity_stem_keys(cand.name, cand.aliases)
        if cand.canonical_key:
            cand_stems.update(_derive_stems_for_key(canonicalize_entity_key(cand.canonical_key)))
        overlap = incoming_stems & cand_stems
        if not overlap:
            continue
        cand_direct = _direct_canonical_keys(cand)
        is_explicit_alias = bool(incoming_direct & cand_direct)
        if not is_explicit_alias and has_numeric_period_conflict(incoming.name, cand.name):
            continue
        best_len = max(len(k) for k in overlap)
        tier2_matches.append((prio, best_len, -idx, cand))

    if tier2_matches:
        tier2_matches.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return tier2_matches[0][3]

    # Tier 3: Character 2-gram / 3-gram similarity (names >= 5 chars + strict numeric guard)
    if len(incoming_canon) >= 5:
        tier3_matches: list[tuple[float, int, int, EntityInstance]] = []
        for idx, cand, cand_canon, prio in compatible:
            if has_numeric_period_conflict(incoming.name, cand.name):
                continue
            cand_surfaces = [(cand.name, cand_canon)]
            for alias in cand.aliases:
                alias_canon = canonicalize_entity_key(alias)
                if alias_canon:
                    cand_surfaces.append((alias, alias_canon))
            best_sim = 0.0
            for raw_surface, surf_canon in cand_surfaces:
                if len(surf_canon) < 5:
                    continue
                if has_numeric_period_conflict(incoming.name, raw_surface):
                    continue
                if _has_antonym_conflict(incoming_canon, surf_canon):
                    continue
                sim = character_ngram_similarity(incoming_canon, surf_canon)
                if sim > best_sim:
                    best_sim = sim
            if best_sim >= fuzzy_threshold:
                tier3_matches.append((round(best_sim, 6), prio, -idx, cand))
        if tier3_matches:
            tier3_matches.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
            return tier3_matches[0][3]

    # Tier 4: Optional embedding vector cosine similarity (+ strict numeric & antonym guards)
    effective_in_vec = incoming_vector or _lookup_entity_vector(incoming, candidate_vectors)
    if effective_in_vec and candidate_vectors:
        tier4_matches: list[tuple[float, int, int, EntityInstance]] = []
        for idx, cand, cand_canon, prio in compatible:
            if has_numeric_period_conflict(incoming.name, cand.name):
                continue
            if _has_antonym_conflict(incoming_canon, cand_canon):
                continue
            cand_vec = _lookup_entity_vector(cand, candidate_vectors)
            if not cand_vec:
                continue
            cos = cosine_similarity(effective_in_vec, cand_vec)
            if cos >= vector_threshold:
                tier4_matches.append((round(cos, 6), prio, -idx, cand))
        if tier4_matches:
            tier4_matches.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
            return tier4_matches[0][3]

    return None


# ---------------------------------------------------------------------------
# 8. Duplicate Entity Discovery & Merge Governance
# ---------------------------------------------------------------------------


def _survivor_rank(entity: EntityInstance, recommended_type: str) -> tuple[int, int, int, int, str]:
    """Score an entity as the canonical merge target (higher tuple wins)."""
    norm_type = _normalize_type_name(entity.entity_type)
    matches_recommended = 1 if norm_type == recommended_type else 0
    is_concrete = 0 if norm_type == "Concept" else 1
    provenance_weight = len(entity.source_doc_ids) * 2 + len(entity.properties)
    name_richness = len(entity.name.strip()) + len(entity.aliases)
    return (
        matches_recommended,
        is_concrete,
        provenance_weight,
        name_richness,
        entity.id,
    )


def suggest_duplicate_entities(
    entities: list[EntityInstance],
    *,
    candidate_vectors: dict[str, list[float]] | None = None,
    min_score: float = 0.78,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Scan persisted entities and return ranked merge governance suggestions.

    Each suggestion dictionary includes:
    ``source_id``, ``source_name``, ``source_type``, ``target_id``, ``target_name``,
    ``target_type``, ``recommended_type``, ``score``, and ``reason``.
    """
    if len(entities) < 2 or limit <= 0:
        return []

    prepared: list[tuple[EntityInstance, str, set[str]]] = []
    for ent in entities:
        canon = canonicalize_entity_key(ent.name) or canonicalize_entity_key(ent.canonical_key)
        if not canon:
            continue
        stems = entity_stem_keys(ent.name, ent.aliases)
        if ent.canonical_key:
            stems.update(_derive_stems_for_key(canonicalize_entity_key(ent.canonical_key)))
        prepared.append((ent, canon, stems))

    suggestions: list[dict[str, Any]] = []
    count = len(prepared)
    for i in range(count):
        ent_a, canon_a, stems_a = prepared[i]
        vec_a = _lookup_entity_vector(ent_a, candidate_vectors)
        for j in range(i + 1, count):
            ent_b, canon_b, stems_b = prepared[j]
            if ent_a.id == ent_b.id:
                continue
            if not _same_scope(ent_a, ent_b):
                continue
            if not are_types_compatible(ent_a.entity_type, ent_b.entity_type):
                continue
            if has_numeric_period_conflict(ent_a.name, ent_b.name):
                continue
            if _has_antonym_conflict(canon_a, canon_b):
                continue

            same_exact_type = (
                _normalize_type_name(ent_a.entity_type).lower()
                == _normalize_type_name(ent_b.entity_type).lower()
            )

            best_score = 0.0
            best_reason = ""

            # Tier 1: Exact canonical key match
            if canon_a == canon_b:
                best_score = 1.0 if same_exact_type else 0.98
                best_reason = f"exact_canonical_key ({canon_a})"
            else:
                # Tier 2: Stem / alias / bilingual acronym intersection
                overlap = stems_a & stems_b
                if overlap:
                    matched_key = max(overlap, key=len)
                    best_score = 0.95 if same_exact_type else 0.93
                    best_reason = f"stem_or_alias_match ({matched_key})"

            # Tier 3: Character n-gram similarity (for names >= 5 chars)
            if len(canon_a) >= 5 and len(canon_b) >= 5:
                ngram_sim = character_ngram_similarity(canon_a, canon_b)
                if ngram_sim > best_score:
                    best_score = ngram_sim
                    best_reason = f"character_ngram_similarity ({ngram_sim:.3f})"

            # Tier 4: Embedding vector cosine similarity
            if vec_a is not None:
                vec_b = _lookup_entity_vector(ent_b, candidate_vectors)
                if vec_b is not None:
                    vec_sim = cosine_similarity(vec_a, vec_b)
                    if vec_sim > best_score:
                        best_score = vec_sim
                        best_reason = f"vector_cosine_similarity ({vec_sim:.3f})"

            if best_score < min_score or not best_reason:
                continue

            rec_type = preferred_entity_type(ent_a.entity_type, ent_b.entity_type)
            if _survivor_rank(ent_a, rec_type) >= _survivor_rank(ent_b, rec_type):
                target, source = ent_a, ent_b
            else:
                target, source = ent_b, ent_a

            suggestions.append(
                {
                    "source_id": source.id,
                    "source_name": source.name,
                    "source_type": source.entity_type,
                    "target_id": target.id,
                    "target_name": target.name,
                    "target_type": target.entity_type,
                    "recommended_type": rec_type,
                    "score": round(best_score, 4),
                    "reason": best_reason,
                }
            )

    suggestions.sort(
        key=lambda item: (-item["score"], item["target_name"], item["source_name"])
    )
    return suggestions[:limit]
