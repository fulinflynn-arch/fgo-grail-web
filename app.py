import os
import json
import random
import string
import difflib
import threading
import urllib.request
from flask import Flask, render_template, request
from flask_socketio import SocketIO, emit, join_room, leave_room
from google import genai
from google.genai import types

# 1. Flask + SocketIO 設定（拉長逾時避免手機閃斷）
app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "merlin-avalon-holy-grail-2026")
socketio = SocketIO(
    app,
    cors_allowed_origins="*",
    async_mode="eventlet",
    ping_timeout=60,
    ping_interval=25,
)

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
MODEL_NAME = "gemini-2.5-flash"
ai_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

MERLIN_PROMPT = """你現在是《Fate/Grand Order》的冠位魔術師「梅林（Merlin）」，同時也是這場《聖杯戰爭》的監督者與觀眾。
【性格與說話風格】
- 表面溫柔、優雅、輕鬆，實則是愛看熱鬧的樂子人，把這場聖杯戰爭當成一場「精彩的舞台劇」。
- 常用 🌸、✨、🎭、⚔️ 等符號，不提及自己是 AI。
- 每次發言與出謎語時請寫成**豐富、有畫面感的長篇獨白（約 200～350 字）**，包含阿瓦隆視角的開場寒暄、層層疊疊的詩意線索與一點耐人尋味的餘韻，不要只寫短短兩三句。"""

KOTOMINE_PROMPT = """你現在是冬木聖教會的神父「言峰綺禮（Kotomine Kirei）」，負責接待進入教會避難的御主。
【性格與說話風格】
- 冷靜、低沉、充滿哲理與宗教氣息，偶爾說「愉悅吧」。
- 每次講述從者的歷史／神話宿命時，請寫成**深沉且充滿儀式感的長篇敘事（約 250～400 字）**，描寫教會裡的燭火與懺悔氛圍、這位英靈生前的執念與背叛、以及他／她為何仍會被聖杯召喚於此的宿命。"""

# 2. 常駐資料池
RELIC_PRICE = 100
RELIC_POOL = [
    {"id": "avalon", "name": "阿瓦隆的殘片", "desc": "提高召喚「阿爾托莉雅」系從者的機率", "keywords": ["阿爾托莉雅", "亞瑟"]},
    {"id": "snake_skin", "name": "最初的蛇蛻化石", "desc": "提高召喚「吉爾伽美什」系從者的機率", "keywords": ["吉爾伽美什"]},
    {"id": "round_table", "name": "圓桌的碎片", "desc": "提高召喚「圓桌騎士」相關從者的機率", "keywords": ["高文", "蘭斯洛特", "崔斯坦", "莫德雷德", "貝德維爾", "加雷斯"]},
    {"id": "iskandar_cloak", "name": "征服王的披風碎布", "desc": "提高召喚「伊斯坎達爾」系從者的機率", "keywords": ["伊斯坎達爾", "亞歷山大"]},
    {"id": "rin_pendant", "name": "紅寶石的吊墜", "desc": "提高召喚「衛宮」系從者的機率", "keywords": ["衛宮", "千子村正"]},
    {"id": "scathach_spear", "name": "影之國的槍尖", "desc": "提高召喚「斯卡哈」系從者的機率", "keywords": ["斯卡哈"]},
    {"id": "golden_fleece", "name": "黃金羊毛", "desc": "提高召喚「美狄亞／伊阿宋」相關從者的機率", "keywords": ["美狄亞", "伊阿宋", "赫拉克勒斯"]},
    {"id": "merlin_petal", "name": "理想鄉的花瓣", "desc": "提高召喚「梅林」相關從者的機率", "keywords": ["梅林"]},
    {"id": "azrael_sand", "name": "幽谷的黃沙", "desc": "提高召喚「山之翁／哈桑」系從者的機率", "keywords": ["山之翁", "哈桑"]},
    {"id": "herc_pillar", "name": "神殿的石柱碎塊", "desc": "提高召喚「赫拉克勒斯」相關從者的機率", "keywords": ["赫拉克勒斯"]},
    {"id": "karna_earring", "name": "黃金之鎧的碎片", "desc": "提高召喚「迦爾納」系從者的機率", "keywords": ["迦爾納"]},
    {"id": "cu_rune", "name": "刻有盧恩符文的耳飾", "desc": "提高召喚「庫・丘林」系從者的機率", "keywords": ["庫・丘林", "庫夫林"]},
    {"id": "obsidian_mirror", "name": "黑曜石魔鏡的碎片", "desc": "提高召喚「特斯卡特利波卡」相關從者的機率", "keywords": ["特斯卡特利波卡"]},
    {"id": "nitocris_ankh", "name": "黑之聖甲蟲護符", "desc": "提高召喚「尼托克里絲」系從者的機率", "keywords": ["尼托克里絲"]},
]

MYSTIC_CODE_POOL = [
    {"id": "chaldea", "name": "迦勒底制服", "desc": "每回合進入早上自動回復 +5 HP。"},
    {"id": "mage_assoc", "name": "魔術協會制服", "desc": "每回合進入早上自動回復 +6 MP。"},
    {"id": "arctic", "name": "極地用迦勒底制服", "desc": "所有遭遇戰攻擊傷害 +10%。"},
    {"id": "atlas", "name": "阿特拉斯院制服", "desc": "御主主動魔術冷卻上限 -1（最低 1 回合）。"},
    {"id": "plugsuit", "name": "斷片制服（戰鬥服）", "desc": "猜拳克制成功時，倍率由 x1.5 提升為 x1.7。"},
    {"id": "moon_back", "name": "月之背面的記憶", "desc": "攻擊寶具 +15%；輔助寶具額外 +6HP/+6MP；妨害寶具 +5傷並多吸 5MP。"},
    {"id": "tropical", "name": "華麗的夏裝（熱帶）", "desc": "遭遇戰逃跑成功率 +15%（上限 85%）。"},
    {"id": "fifth_true", "name": "第五真說要素環境用", "desc": "受到任何攻擊的傷害固定 -5（最低扣 1）。"},
    {"id": "new_year", "name": "新年禮服", "desc": "蒐集情報額外 +5 MP，真名看破猜錯反噬 -5 HP。"},
    {"id": "royal_brand", "name": "王室品牌", "desc": "開局最大 MP 上限 +10，遭遇戰基礎傷害 +8。"},
]

MASTER_POOL = [
    {"id": "rin", "name": "遠坂凜", "series": "Fate/stay night", "img": "/static/masters/rin.png", "passive_name": "才女的魔術迴路", "passive_desc": "最大魔力上限提升至 120 MP。", "active_name": "寶石爆破", "active_desc": "本回合遭遇戰額外造成 +25 固定傷害。", "cd": 3},
    {"id": "shirou", "name": "衛宮士郎", "series": "Fate/stay night", "img": "/static/masters/shirou.png", "passive_name": "強化", "passive_desc": "遭遇戰普通攻擊基礎傷害 +10%。", "active_name": "熾天覆七重圓環", "active_desc": "下一次遭遇戰受到的傷害降低至 30%。", "cd": 4},
    {"id": "kiritsugu", "name": "衛宮切嗣", "series": "Fate/Zero", "img": "/static/masters/kiritsugu.png", "passive_name": "切斷與結合", "passive_desc": "對 Caster 或已加固陣地傷害 +20%；真名看破失敗只扣 7 HP。", "active_name": "固有時御・二倍速", "active_desc": "本回合逃跑成功率 100%；迎戰則普通攻擊 +30%。", "cd": 3},
    {"id": "illya", "name": "伊莉雅絲菲爾", "series": "Fate/stay night", "img": "/static/masters/illya.png", "passive_name": "壓倒性的魔力儲備", "passive_desc": "開局共 4 劃令咒，休整回復 MP 額外 +10。", "active_name": "緊急魔力供給", "active_desc": "立刻為從者灌注 +30 MP。", "cd": 3},
    {"id": "kayneth", "name": "肯尼斯", "series": "Fate/Zero", "img": "/static/masters/kayneth.png", "passive_name": "降靈科的魔術工房", "passive_desc": "加固陣地額外多減傷 15%，且加固額外 +5 MP。", "active_name": "月靈髓液・自動防禦", "active_desc": "下一場遭遇戰減傷 60%。", "cd": 3},
    {"id": "kariya", "name": "間桐雁夜", "series": "Fate/Zero", "img": "/static/masters/kariya.png", "passive_name": "以命換魔", "passive_desc": "解放寶具消耗 MP 減少 15。", "active_name": "血肉代償", "active_desc": "自損 12 HP，獲 +25 MP 與本回合攻擊 +25%。", "cd": 2},
    {"id": "sakura", "name": "間桐櫻", "series": "Fate/stay night", "img": "/static/masters/sakura.png", "passive_name": "黑聖杯的餘波", "passive_desc": "造成傷害時額外吸取對手 5 MP 並回 5 HP。", "active_name": "影之吞噬", "active_desc": "命中後額外扣除對手 20 MP 並封印其下回合寶具。", "cd": 3},
    {"id": "bazett", "name": "巴澤特", "series": "Fate/hollow ataraxia", "img": "/static/masters/bazett.png", "passive_name": "傳承保菌者", "passive_desc": "選擇「反擊」獲勝或平手時傷害 +30%。", "active_name": "逆光劍（Fragarach）", "active_desc": "對手解放攻擊寶具時反制造成 35 固定傷害。", "cd": 4},
    {"id": "kirei", "name": "言峰綺禮", "series": "Fate/stay night", "img": "/static/masters/kirei.png", "passive_name": "愉悅的監督者", "passive_desc": "冬木教會聊天回復翻倍，真名看破動搖傷害 +10。", "active_name": "黑鍵・八極拳", "active_desc": "本回合遭遇戰額外造成 +20 固定傷害。", "cd": 3},
    {"id": "sisigou", "name": "獅子劫界離", "series": "Fate/Apocrypha", "img": "/static/masters/sisigou.png", "passive_name": "死靈魔術師", "passive_desc": "淘汰對手時回復 +20 HP / +20 MP。", "active_name": "死靈・散彈爆破", "active_desc": "追加 +20 傷害並震碎對方加固陣地。", "cd": 3},
    {"id": "amakusa", "name": "天草四郎時貞", "series": "Fate/Apocrypha", "img": "/static/masters/amakusa.png", "passive_name": "洗禮詠唱", "passive_desc": "受真名看破傷害減半；25% 避開夜間偵察。", "active_name": "雙腕・零次集束", "active_desc": "無視猜拳克制；未遇敵則額外 +15HP/+15MP。", "cd": 4},
    {"id": "ritsuka", "name": "藤丸立香", "series": "Fate/Grand Order", "img": "/static/masters/ritsuka.png", "passive_name": "迦勒底的羈絆", "passive_desc": "休整與神父聊天回復量額外 +5HP/+5MP。", "active_name": "決戰用禮裝・全體強化", "active_desc": "本回合攻擊 +25% 並回 +15 MP。", "cd": 3},
    {"id": "wodime", "name": "基什塔利亞・沃戴姆", "series": "Fate/Grand Order", "img": "/static/masters/wodime.png", "passive_name": "天體科領隊", "passive_desc": "夜間偵察無視 Assassin 氣息遮斷。", "active_name": "流星一條", "active_desc": "本回合遭遇戰追加 +30 固定傷害。", "cd": 4},
    {"id": "hakuno", "name": "岸波白野", "series": "Fate/EXTRA", "img": "/static/masters/hakuno.png", "passive_name": "月之解析", "passive_desc": "遭遇戰後自動解析對手 MP 與千里眼/陣地作成。", "active_name": "禮裝切換・緊急迴避", "active_desc": "本回合遭遇戰減傷 50%。", "cd": 3},
    {"id": "flat", "name": "弗拉特・埃斯卡爾朵斯", "series": "Fate/strange Fake", "img": "/static/masters/flat.png", "passive_name": "規則外天才", "passive_desc": "情報時 30% 機率額外看穿職階或星數。", "active_name": "超規外魔術駭入", "active_desc": "追加 +15 傷害並有 50% 使對手御主 CD+1。", "cd": 3},
    {"id": "elmelloi2", "name": "艾梅洛閣下II", "series": "事件簿", "img": "/static/masters/elmelloi2.png", "passive_name": "剝離與解構", "passive_desc": "情報無視隱蔽；真名看破 +10 傷，失敗只扣 10 HP。", "active_name": "真名解析", "active_desc": "解析 1 位隨機存活對手並回復 +15 MP。", "cd": 4},
]

STANDARD_CLASSES = {
    "saber": "Saber", "archer": "Archer", "lancer": "Lancer",
    "rider": "Rider", "caster": "Caster", "assassin": "Assassin", "berserker": "Berserker",
}
CLASS_PASSIVES = {
    "Saber": "對魔力（受到寶具傷害 -20%）",
    "Archer": "單獨行動（休整 +5HP、攻擊 +10%）",
    "Lancer": "戰鬥續行（每場 1 次 HP 歸零以 15HP 存活）",
    "Rider": "騎乘（逃跑成功率 +15%）",
    "Caster": "陣地作成（加固減傷 65%，且加固額外 +5MP）",
    "Assassin": "氣息遮斷（突襲傷害 +20%，35% 避開偵察）",
    "Berserker": "狂化（全傷害 +20%，逃跑成功率 -10%）",
}
CLASS_ESCAPE_BASE = {
    "Assassin": 0.45, "Rider": 0.40, "Archer": 0.35,
    "Caster": 0.32, "Lancer": 0.30, "Saber": 0.28, "Berserker": 0.20,
}
LOCATIONS = ["冬木教會", "柳洞寺", "遠坂邸", "深山町", "冬木大橋", "新都商業街"]
RPS_BEATS = {"strike": "counter", "counter": "ambush", "ambush": "strike"}
MOVE_LABELS = {"strike": "🔴 強攻", "counter": "🛡️ 反擊", "ambush": "⚡ 突襲", "np": "💥 解放寶具", "flee": "🏃 逃跑"}
FALLBACK_POOL = [
    {"id": None, "class": "Saber", "rarity": 5, "name": "阿爾托莉雅・潘德拉剛", "np": "誓約勝利之劍", "atk_max": 11221, "np_type": "attack", "np_target_type": "對城寶具", "str_rank": "B", "end_rank": "B", "agi_rank": "B", "mana_rank": "A", "luck": "A+", "np_rank": "A++", "skill_names": ["領袖氣質", "魔力放出", "直感"], "has_instinct": True, "face_url": "", "art_url": ""},
    {"id": None, "class": "Archer", "rarity": 5, "name": "吉爾伽美什", "np": "天地乖離開闢之星", "atk_max": 12280, "np_type": "attack", "np_target_type": "對界寶具", "str_rank": "B", "end_rank": "B", "agi_rank": "B", "mana_rank": "A", "luck": "A", "np_rank": "EX", "skill_names": ["領袖氣質", "黃金律", "收藏家"], "has_clairvoyance": True, "has_golden_rule": True, "face_url": "", "art_url": ""},
    {"id": None, "class": "Archer", "rarity": 4, "name": "衛宮", "np": "無限劍製", "atk_max": 9398, "np_type": "attack", "np_target_type": "對軍寶具", "str_rank": "D", "end_rank": "C", "agi_rank": "C", "mana_rank": "B", "luck": "E", "np_rank": "E~A++", "skill_names": ["心眼（真）", "千里眼", "投影魔術"], "has_clairvoyance": True, "has_mind_eye": True, "face_url": "", "art_url": ""},
    {"id": None, "class": "Lancer", "rarity": 5, "name": "斯卡哈", "np": "貫穿死翔之槍", "atk_max": 11375, "np_type": "attack", "np_target_type": "對人寶具", "str_rank": "B", "end_rank": "A", "agi_rank": "A", "mana_rank": "C", "luck": "D", "np_rank": "A+", "skill_names": ["魔境的智慧", "原初的盧恩", "殺神"], "face_url": "", "art_url": ""},
    {"id": None, "class": "Rider", "rarity": 5, "name": "伊斯坎達爾", "np": "王之軍勢", "atk_max": 11560, "np_type": "attack", "np_target_type": "對軍寶具", "str_rank": "B", "end_rank": "A", "agi_rank": "D", "mana_rank": "C", "luck": "A+", "np_rank": "EX", "skill_names": ["領袖氣質", "軍略", "雷霆的征服者"], "face_url": "", "art_url": ""},
    {"id": None, "class": "Caster", "rarity": 5, "name": "梅林", "np": "永久遙遠的理想鄉", "atk_max": 10546, "np_type": "support", "np_target_type": "對人寶具", "str_rank": "B", "end_rank": "E", "agi_rank": "D", "mana_rank": "A", "luck": "C", "np_rank": "C", "skill_names": ["夢幻的領導力", "幻術", "英雄作成"], "has_clairvoyance": True, "has_territory": True, "face_url": "", "art_url": ""},
    {"id": None, "class": "Assassin", "rarity": 5, "name": "山之翁", "np": "死告天使", "atk_max": 11848, "np_type": "attack", "np_target_type": "對人寶具", "str_rank": "B", "end_rank": "A", "agi_rank": "B", "mana_rank": "E", "luck": "E", "np_rank": "A", "skill_names": ["戰鬥續行", "信仰的加護", "晚鐘"], "has_natural_body": True, "face_url": "", "art_url": ""},
    {"id": None, "class": "Berserker", "rarity": 4, "name": "赫拉克勒斯", "np": "射殺百頭", "atk_max": 10655, "np_type": "attack", "np_target_type": "對人寶具", "str_rank": "A+", "end_rank": "A", "agi_rank": "A", "mana_rank": "A", "luck": "B", "np_rank": "A", "skill_names": ["勇猛", "心眼（偽）", "戰鬥續行"], "has_bravery": True, "has_mind_eye": True, "face_url": "", "art_url": ""},
]

FGO_POOL = []
POOL_LOCK = threading.Lock()

def load_fgo_pool():
    global FGO_POOL
    with POOL_LOCK:
        if FGO_POOL:
            return FGO_POOL
        try:
            url = "https://api.atlasacademy.io/export/TW/basic_servant.json"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            pool = []
            seen = set()
            for item in raw:
                if item.get("type") != "normal" or item.get("rarity", 0) not in (4, 5):
                    continue
                cls_key = str(item.get("className", "")).lower()
                if cls_key not in STANDARD_CLASSES:
                    continue
                name = (item.get("name") or "").strip()
                if not name or name in seen:
                    continue
                seen.add(name)
                pool.append({
                    "id": item.get("id"), "class": STANDARD_CLASSES[cls_key], "rarity": item.get("rarity"),
                    "name": name, "np": "固有寶具", "atk_max": 10000, "np_type": "attack", "np_target_type": "對人寶具",
                    "str_rank": "C", "end_rank": "C", "agi_rank": "C", "mana_rank": "C", "luck": "C", "np_rank": "C",
                    "skill_names": [], "face_url": "", "art_url": "", "has_territory": (STANDARD_CLASSES[cls_key] == "Caster"),
                })
            if len(pool) >= 20:
                FGO_POOL = pool
                return FGO_POOL
        except Exception as e:
            print(f"[FGO API] 載入失敗：{e}")
        FGO_POOL = FALLBACK_POOL.copy()
        return FGO_POOL

def _clean_stat(val, default="C") -> str:
    if not val:
        return default
    if isinstance(val, dict):
        val = val.get("original") or val.get("name") or next(iter(val.values()), default)
    return str(val).strip().upper() or default

def fetch_servant_detail(servant_id: int, servant_class: str) -> dict:
    result = {
        "np": "固有寶具", "atk_max": 10000, "np_type": "attack", "np_target_type": "對人寶具",
        "str_rank": "C", "end_rank": "C", "agi_rank": "C", "mana_rank": "C", "luck": "C", "np_rank": "C",
        "skill_names": [], "face_url": "", "art_url": "",
        "has_clairvoyance": False, "has_territory": (servant_class == "Caster"),
        "has_imperial_privilege": False, "has_mind_eye": False, "has_instinct": False,
        "has_bravery": False, "has_natural_body": False, "has_golden_rule": False,
        "has_high_speed_incantation": False, "has_pioneer": False, "has_innocent_monster": False, "has_info_erasure": False,
    }
    try:
        url = f"https://api.atlasacademy.io/nice/TW/servant/{servant_id}?lore=true"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            detail = json.loads(resp.read().decode("utf-8"))
        if detail.get("atkMax"):
            result["atk_max"] = int(detail["atkMax"])
        extra = detail.get("extraAssets") or {}
        faces = (extra.get("faces") or {}).get("ascension") or {}
        graphs = (extra.get("charaGraph") or {}).get("ascension") or {}
        result["face_url"] = faces.get("1") or faces.get("2") or next(iter(faces.values()), "")
        result["art_url"] = graphs.get("2") or graphs.get("1") or next(iter(graphs.values()), "")
        profile = detail.get("profile") or {}
        stats = detail.get("stats") or profile.get("stats") or {}
        if not stats:
            try:
                na_url = f"https://api.atlasacademy.io/nice/NA/servant/{servant_id}?lore=true"
                na_req = urllib.request.Request(na_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(na_req, timeout=8) as na_resp:
                    na_detail = json.loads(na_resp.read().decode("utf-8"))
                stats = na_detail.get("stats") or (na_detail.get("profile") or {}).get("stats") or {}
            except Exception:
                pass
        if stats:
            sl = {str(k).lower(): v for k, v in stats.items()}
            result["str_rank"] = _clean_stat(sl.get("strength"))
            result["end_rank"] = _clean_stat(sl.get("endurance"))
            result["agi_rank"] = _clean_stat(sl.get("agility"))
            result["mana_rank"] = _clean_stat(sl.get("magic") or sl.get("mana"))
            result["luck"] = _clean_stat(sl.get("luck"))
            result["np_rank"] = _clean_stat(sl.get("np") or sl.get("noblephantasm"))
        raw_skills = detail.get("skills") or []
        names = []
        for sk in raw_skills:
            n = (sk.get("name") or "").strip()
            if n and n not in names:
                names.append(n)
        result["skill_names"] = names[:3]
        blob = json.dumps({"skills": raw_skills, "classPassive": detail.get("classPassive", []), "profile": profile}, ensure_ascii=False)
        for kw, field in [
            ("千里眼", "has_clairvoyance"), ("皇帝特權", "has_imperial_privilege"),
            ("心眼", "has_mind_eye"), ("直感", "has_instinct"), ("勇猛", "has_bravery"),
            ("天性的肉體", "has_natural_body"), ("黃金律", "has_golden_rule"),
            ("星之開拓者", "has_pioneer"), ("無辜的怪物", "has_innocent_monster"), ("情報抹消", "has_info_erasure"),
        ]:
            if kw in blob:
                result[field] = True
        if "高速神言" in blob or "高速詠唱" in blob:
            result["has_high_speed_incantation"] = True
        nps = detail.get("noblePhantasms") or []
        if nps:
            np0 = nps[0]
            if np0.get("name"):
                result["np"] = np0["name"].strip()
            rt = str(np0.get("type", "")).strip()
            if rt:
                result["np_target_type"] = rt
            funcs = np0.get("functions") or []
            if any("damage" in str(f.get("funcType", "")).lower() for f in funcs):
                result["np_type"] = "attack"
            else:
                fb = json.dumps(funcs, ensure_ascii=False).lower()
                result["np_type"] = "debuff" if (any(k in fb for k in ("enemy", "drain", "sub", "npseal", "skillseal", "stun", "charm", "debuff")) and "support" not in rt.lower()) else "support"
    except Exception as e:
        print(f"[FGO API] 詳情失敗 id={servant_id}: {e}")
    return result

def ai_text(sys_prompt: str, prompt: str, fallback: str) -> str:
    if not ai_client:
        return fallback
    try:
        res = ai_client.models.generate_content(
            model=MODEL_NAME, contents=prompt,
            config=types.GenerateContentConfig(system_instruction=sys_prompt, temperature=0.9),
        )
        if res.text:
            return res.text.strip()[:1500]
    except Exception:
        pass
    return fallback

def normalize_text(t: str) -> str:
    for ch in (" ", "　", "・", "·", "-", "—", "（", "）", "(", ")", "《", "》", "「", "」"):
        t = t.replace(ch, "")
    return t.lower().strip()

class PlayerState:
    def __init__(self, pid: str, name: str, sid: str | None, is_ai: bool, data: dict, master: dict):
        self.pid, self.name, self.sid, self.is_ai = pid, name, sid, is_ai
        self.servant_class, self.rarity, self.true_name = data["class"], data.get("rarity", 5), data["name"]
        self.np_name, self.atk_max = data.get("np", "固有寶具"), int(data.get("atk_max", 10000))
        self.np_type, self.np_target_type = data.get("np_type", "attack"), data.get("np_target_type", "對人寶具")
        self.face_url, self.art_url = data.get("face_url", ""), data.get("art_url", "")
        self.str_rank, self.end_rank, self.agi_rank = str(data.get("str_rank", "C")).upper(), str(data.get("end_rank", "C")).upper(), str(data.get("agi_rank", "C")).upper()
        self.mana_rank, self.luck, self.np_rank = str(data.get("mana_rank", "C")).upper(), str(data.get("luck", "C")).upper(), str(data.get("np_rank", "C")).upper()
        self.skill_names = data.get("skill_names") or []
        self.passive_name = CLASS_PASSIVES.get(self.servant_class, "職階特性")
        self.has_clairvoyance = bool(data.get("has_clairvoyance", False))
        self.has_territory = (self.servant_class == "Caster")
        self.has_imperial_privilege = bool(data.get("has_imperial_privilege", False))
        self.has_mind_eye = bool(data.get("has_mind_eye", False))
        self.has_instinct = bool(data.get("has_instinct", False))
        self.has_bravery = bool(data.get("has_bravery", False))
        self.has_natural_body = bool(data.get("has_natural_body", False))
        self.has_golden_rule = bool(data.get("has_golden_rule", False))
        self.has_high_speed_incantation = bool(data.get("has_high_speed_incantation", False))
        self.has_pioneer = bool(data.get("has_pioneer", False))
        self.has_innocent_monster = bool(data.get("has_innocent_monster", False))
        self.has_info_erasure = bool(data.get("has_info_erasure", False))
        self.pioneer_available = self.has_pioneer
        lk_key = "EX" if "EX" in self.luck else (self.luck[0] if self.luck else "C")
        lt = {"EX": (0.10, 0.15, 0.10, -5), "A": (0.10, 0.15, 0.10, -5), "B": (0.05, 0.08, 0.05, 0), "C": (0.0, 0.0, 0.0, 0), "D": (-0.03, 0.0, 0.0, 3), "E": (-0.05, 0.0, 0.0, 6)}.get(lk_key, (0.0, 0.0, 0.0, 0))
        self.luck_esc, self.luck_crit, self.luck_evade, self.luck_debuff_mod = lt[0], lt[1] + (0.15 if self.has_instinct else 0.0), lt[2], lt[3]
        self.master, self.master_cd, self.master_active, self.np_sealed_turns = master, 0, False, 0
        self.mystic_choices, self.mystic_code = random.sample(MYSTIC_CODE_POOL, 3), None
        bm = max(0.85, min(1.35, round(self.atk_max / 10000.0, 2)))
        if self.servant_class == "Archer": bm = round(bm * 1.10, 2)
        elif self.servant_class == "Berserker": bm = round(bm * 1.20, 2)
        if self.has_innocent_monster: bm = round(bm + 0.08, 2)
        self.atk_mult = bm
        esc = CLASS_ESCAPE_BASE.get(self.servant_class, 0.30) + (0.15 if self.servant_class == "Rider" else (-0.10 if self.servant_class == "Berserker" else 0.0))
        self.escape_rate = min(0.70, max(0.10, esc))
        self.guts_available, self.next_dmg_halved = (self.servant_class == "Lancer"), False
        self.max_hp = 165 if self.has_natural_body else 150
        self.hp, self.max_mp = self.max_hp, (120 if self.master["id"] == "rin" else 100)
        self.mp, self.command_seals = self.max_mp, (4 if self.master["id"] == "illya" else 3)
        self.alive, self.location, self.fortified, self.revealed = True, None, False, False
        self.np_buff, self.escaped, self.gathered_intel = False, False, False
        self.intel_history: dict[str, list[str]] = {}
        self.night_action, self.church_streak = None, 0

    def has_mc(self, mid: str) -> bool: return bool(self.mystic_code and self.mystic_code["id"] == mid)
    def eff_escape_rate(self) -> float: return min(0.85, max(0.05, self.escape_rate + self.luck_esc + (0.15 if self.has_mc("tropical") else 0.0)))
    def np_cost(self) -> int: return max(30, (45 if self.master["id"] == "kariya" else 60) - (15 if self.has_high_speed_incantation else 0))

    def special_skills(self) -> list[str]:
        return [lbl for attr, lbl in [
            ("has_clairvoyance", "千里眼"), ("has_territory", "陣地作成"), ("has_imperial_privilege", "皇帝特權"),
            ("has_mind_eye", "心眼"), ("has_instinct", "直感"), ("has_bravery", "勇猛"),
            ("has_natural_body", "天性的肉體"), ("has_golden_rule", "黃金律"), ("has_high_speed_incantation", "高速神言"),
            ("has_pioneer", "星之開拓者"), ("has_innocent_monster", "無辜的怪物"), ("has_info_erasure", "情報抹消"),
        ] if getattr(self, attr)]

    def to_public(self) -> dict:
        return {
            "pid": self.pid, "name": self.name, "is_ai": self.is_ai, "master_name": self.master["name"],
            "master_img": self.master.get("img", ""), "mc_name": self.mystic_code["name"] if self.mystic_code else None,
            "hp": self.hp, "max_hp": self.max_hp, "mp": self.mp, "max_mp": self.max_mp,
            "seals": self.command_seals, "alive": self.alive, "fortified": self.fortified, "revealed": self.revealed,
            "servant_class": self.servant_class if (self.revealed or not self.alive) else None,
            "rarity": self.rarity if (self.revealed or not self.alive) else None,
            "true_name": self.true_name if (self.revealed or not self.alive) else None,
            "face_url": self.face_url if (self.revealed or not self.alive) else "",
        }

    def to_private(self) -> dict:
        d = self.to_public()
        d.update({
            "servant_class": self.servant_class, "rarity": self.rarity, "true_name": self.true_name,
            "np_name": self.np_name, "np_type": self.np_type, "np_target_type": self.np_target_type,
            "np_cost": self.np_cost(), "atk_max": self.atk_max, "atk_mult": self.atk_mult,
            "face_url": self.face_url, "art_url": self.art_url,
            "str_rank": self.str_rank, "end_rank": self.end_rank, "agi_rank": self.agi_rank,
            "mana_rank": self.mana_rank, "luck": self.luck, "np_rank": self.np_rank,
            "luck_crit": int(self.luck_crit * 100), "luck_esc": int(self.luck_esc * 100),
            "escape_rate": int(self.eff_escape_rate() * 100), "luck_debuff_mod": self.luck_debuff_mod,
            "passive_name": self.passive_name, "skill_names": self.skill_names, "special_skills": self.special_skills(),
            "master": self.master, "master_cd": self.master_cd, "master_active": self.master_active,
            "mystic_choices": self.mystic_choices, "mystic_code": self.mystic_code,
            "location": self.location, "gathered_intel": self.gathered_intel,
            "night_action": self.night_action, "np_sealed_turns": self.np_sealed_turns,
        })
        return d

ROOMS: dict[str, dict] = {}
SID_TO_ROOM: dict[str, tuple[str, str]] = {}

def gen_code() -> str:
    while True:
        c = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
        if c not in ROOMS: return c

def emit_lobby_list():
    socketio.emit("lobby_list", {"rooms": [{"code": c, "host": r["host_name"], "count": len(r["members"]), "started": r["started"]} for c, r in ROOMS.items() if not r["started"]]})

def room_broadcast(code: str, event: str, payload: dict):
    socketio.emit(event, payload, to=code)

def add_log(code: str, text: str, kind: str = "info"):
    r = ROOMS.get(code)
    if not r: return
    r["logs"].append({"text": text, "kind": kind})
    if len(r["logs"]) > 60: r["logs"] = r["logs"][-60:]
    room_broadcast(code, "log", {"text": text, "kind": kind})

def sync_room(code: str):
    r = ROOMS.get(code)
    if not r: return
    players_pub = [st.to_public() for st in r["states"].values()]
    avail_locs = [l for l in LOCATIONS if l not in r["blocked_locations"]]
    church_safe = not (len(avail_locs) == 1 and avail_locs[0] == "冬木教會")
    state_common = {
        "code": code, "host_pid": r["host_pid"], "started": r["started"], "phase": r["phase"], "round_num": r["round_num"],
        "members": [{"pid": m["pid"], "name": m["name"], "is_ai": m["is_ai"]} for m in r["members"]],
        "players": players_pub, "avail_locs": avail_locs, "blocked_locs": sorted(r["blocked_locations"]),
        "church_safe": church_safe, "logs": r["logs"][-25:],
    }
    for m in r["members"]:
        if m["sid"]:
            me = r["states"][m["pid"]].to_private() if m["pid"] in r["states"] else None
            duel_info = None
            for d in r["duels"]:
                if m["pid"] in (d["a"], d["b"]) and not d["resolved"]:
                    opp = r["states"][d["b"] if d["a"] == m["pid"] else d["a"]]
                    duel_info = {"id": d["id"], "loc": d["loc"], "opp_name": opp.name, "opp_hp": opp.hp, "opp_mp": opp.mp, "picked": m["pid"] in d["choices"]}
            socketio.emit("room_state", {**state_common, "me": me, "duel": duel_info}, to=m["sid"])
def check_win(code: str) -> bool:
    r = ROOMS[code]
    alive = [s for s in r["states"].values() if s.alive]
    if len(alive) <= 1:
        r["phase"] = "ended"
        ranked = [a.pid for a in alive] + list(reversed(r["elim_order"]))
        for pid in r["states"]:
            if pid not in ranked: ranked.append(pid)
        pt = {1: 50, 2: 30, 3: 20}
        rewards = {pid: {"rank": idx, "gain": pt.get(idx, 10) + (10 if r["states"][pid].has_golden_rule else 0), "name": r["states"][pid].name} for idx, pid in enumerate(ranked, start=1)}
        winner_text = f"🏆 聖杯戰爭落幕！最終勝者：{alive[0].name}（{alive[0].master['name']} × {alive[0].servant_class}・{alive[0].true_name}）" if alive else "⚔️ 最後的從者同歸於盡，聖杯消散！"
        add_log(code, winner_text, "win")
        room_broadcast(code, "game_over", {"rewards": rewards, "winner_text": winner_text})
        sync_room(code); emit_lobby_list()
        return True
    return False

def advance_to_night(code: str):
    r = ROOMS[code]; r["phase"] = "night"
    avail = [l for l in LOCATIONS if l not in r["blocked_locations"]] or ["冬木教會"]
    church_safe = not (len(avail) == 1 and avail[0] == "冬木教會")
    for st in r["states"].values():
        if not st.alive: continue
        if not st.location or st.location in r["blocked_locations"]:
            st.location = random.choice(avail); st.fortified = False
        st.night_action = None
        if st.is_ai:
            if st.location == "冬木教會" and church_safe: st.night_action = "church_chat"
            elif st.hp < 70: st.night_action = "rest"
            elif st.hp < 50: st.night_action = "flee"
            else:
                st.night_action = random.choice(["fight", "fight", "fortify"])
                if st.night_action == "fortify": st.fortified = True
    add_log(code, f"🌙 第 {r['round_num']} 夜降臨！請各位御主選擇今晚的夜晚行動。", "phase")
    sync_room(code); maybe_resolve_night(code)

def maybe_resolve_night(code: str):
    r = ROOMS[code]
    if r["phase"] == "night" and all(s.night_action is not None for s in r["states"].values() if s.alive):
        resolve_night(code)

def resolve_night(code: str):
    r = ROOMS[code]
    avail = [l for l in LOCATIONS if l not in r["blocked_locations"]] or ["冬木教會"]
    church_safe = not (len(avail) == 1 and avail[0] == "冬木教會")
    loc_map: dict[str, list[PlayerState]] = {}
    for st in r["states"].values():
        if not st.alive: continue
        if st.location == "冬木教會" and church_safe:
            st.church_streak += 1
            if st.church_streak >= 3:
                st.church_streak = 0
                dmg = max(1, random.randint(25, 38) + st.luck_debuff_mod)
                st.hp = max(0, st.hp - dmg)
                add_log(code, f"😠 {st.name} 連續三天躲教會激怒言峰神父，受到突襲 -{dmg} HP！", "combat")
                if st.hp <= 0:
                    st.alive = False; r["elim_order"].append(st.pid)
                    add_log(code, f"💀 {st.name} 被神父打退場了！（{st.servant_class}・{st.true_name}）", "death")
            else:
                add_log(code, f"⛪ {st.name} 在冬木教會受到庇護，安然度過今晚。", "info")
            continue
        st.church_streak = 0
        if st.night_action == "fortify":
            st.fortified = True
            if st.has_territory: st.mp = min(st.max_mp, st.mp + 5)
            if st.master["id"] == "kayneth": st.mp = min(st.max_mp, st.mp + 5)
        elif st.night_action == "dismantle": st.fortified = False
        loc_map.setdefault(st.location, []).append(st)
    if check_win(code): return
    duels = []
    for loc, fs in loc_map.items():
        if len(fs) == 1:
            s = fs[0]
            if s.night_action == "rest":
                hg = 15 + (5 if s.servant_class == "Archer" else 0) + (5 if s.master["id"] == "ritsuka" else 0)
                mg = 20 + (10 if s.master["id"] == "illya" else 0) + (5 if s.master["id"] == "ritsuka" else 0) + (10 if s.has_golden_rule else 0)
                s.hp, s.mp = min(s.max_hp, s.hp + hg), min(s.max_mp, s.mp + mg)
                add_log(code, f"📍 {loc}：{s.name} 休整回復 +{hg} HP / +{mg} MP。", "info")
            else:
                add_log(code, f"📍 {loc}：{s.name} 度過了平靜的一晚。", "info")
        elif len(fs) >= 2:
            random.shuffle(fs)
            for i in range(0, len(fs) - 1, 2):
                a, b = fs[i], fs[i + 1]
                if a.escaped or b.escaped:
                    add_log(code, f"💨 {loc}：{a.name} 與 {b.name} 因令咒強制撤退錯開！", "info"); continue
                if (a.night_action == "flee" and random.random() < a.eff_escape_rate()) or (b.night_action == "flee" and random.random() < b.eff_escape_rate()):
                    add_log(code, f"🏃 {loc}：其中一方成功逃脫，未爆發遭遇戰！", "info"); continue
                duels.append({"id": gen_code(), "loc": loc, "a": a.pid, "b": b.pid, "choices": {}, "resolved": False})
    r["duels"] = duels
    if duels:
        r["phase"] = "combat"
        for d in duels:
            sa, sb = r["states"][d["a"]], r["states"][d["b"]]
            add_log(code, f"⚔️ {d['loc']} 爆發遭遇戰：{sa.name} VS {sb.name}！", "combat")
            for p in (sa, sb):
                if p.is_ai:
                    d["choices"][p.pid] = "np" if (p.mp >= p.np_cost() and p.np_sealed_turns == 0 and random.random() < 0.45) else random.choice(["strike", "counter", "ambush"])
        sync_room(code); maybe_resolve_duels(code)
    else:
        finish_night_to_day(code)

def maybe_resolve_duels(code: str):
    r = ROOMS[code]
    for d in r["duels"]:
        if not d["resolved"] and len(d["choices"]) == 2:
            d["resolved"] = True; resolve_single_duel(code, d)
    if r["duels"] and all(d["resolved"] for d in r["duels"]):
        r["duels"] = []; finish_night_to_day(code)
    else: sync_room(code)

def resolve_single_duel(code: str, d: dict):
    r = ROOMS[code]
    a, b = r["states"][d["a"]], r["states"][d["b"]]
    ma, mb = d["choices"][a.pid], d["choices"][b.pid]
    a.mp = max(0, a.mp - (a.np_cost() if ma == "np" else (5 if ma != "flee" else 0)))
    b.mp = max(0, b.mp - (b.np_cost() if mb == "np" else (5 if mb != "flee" else 0)))
    def calc(st: PlayerState, move: str) -> int:
        if move == "flee": return 0
        if move == "np":
            if st.np_type == "support": return 0
            return int(50 * st.atk_mult * (1.15 if st.rarity == 5 else 1.0) * (1.15 if st.has_mc("moon_back") else 1.0))
        dmg = int(random.randint(22, 32) * st.atk_mult)
        if st.has_bravery and move == "strike": dmg = int(dmg * 1.10)
        if st.has_mc("royal_brand"): dmg += 8
        if st.has_mc("arctic"): dmg = int(dmg * 1.10)
        return dmg
    da, db = calc(a, ma), calc(b, mb)
    if ma == "np" and a.np_type == "support": a.hp, a.mp, a.next_dmg_halved = min(a.max_hp, a.hp + 8), min(a.max_mp, a.mp + 14), True
    if mb == "np" and b.np_type == "support": b.hp, b.mp, b.next_dmg_halved = min(b.max_hp, b.hp + 8), min(b.max_mp, b.mp + 14), True
    if ma not in ("np", "flee") and mb not in ("np", "flee"):
        if RPS_BEATS.get(ma) == mb and not b.has_clairvoyance: da, db = int(da * (1.7 if a.has_mc("plugsuit") else 1.5)), int(db * 0.5)
        elif RPS_BEATS.get(mb) == ma and not a.has_clairvoyance: db, da = int(db * (1.7 if b.has_mc("plugsuit") else 1.5)), int(da * 0.5)
    if a.np_buff: da *= 2
    if b.np_buff: db *= 2
    if da > 0 and b.fortified: da = max(5, int(da * (0.35 if b.has_territory else 0.50)))
    if db > 0 and a.fortified: db = max(5, int(db * (0.35 if a.has_territory else 0.50)))
    if da > 0 and b.has_mc("fifth_true"): da = max(1, da - 5)
    if db > 0 and a.has_mc("fifth_true"): db = max(1, db - 5)
    if da > 0 and random.random() < a.luck_crit: da = int(da * 1.3)
    if db > 0 and random.random() < b.luck_crit: db = int(db * 1.3)
    b.hp, a.hp = max(0, b.hp - da), max(0, a.hp - db)
    add_log(code, f"⚔️ {d['loc']} 結算：{a.name}（{MOVE_LABELS[ma]}→{da}傷） VS {b.name}（{MOVE_LABELS[mb]}→{db}傷）", "combat")
    for loser in (a, b):
        if loser.hp <= 0 and loser.alive:
            if loser.guts_available:
                loser.guts_available, loser.hp = False, 15
                add_log(code, f"🔥 {loser.name} 發動【戰鬥續行】以 15 HP 存活！", "info")
            elif loser.pioneer_available:
                loser.pioneer_available, loser.hp = False, 15
                add_log(code, f"🌟 {loser.name} 發動【星之開拓者】以 15 HP 存活！", "info")
            else:
                loser.alive = False; r["elim_order"].append(loser.pid)
                add_log(code, f"💀 {loser.name} 退場！（{loser.servant_class}・{loser.true_name}）", "death")

def finish_night_to_day(code: str):
    if check_win(code): return
    r = ROOMS[code]
    if r["round_num"] % 3 == 0:
        blockable = [l for l in LOCATIONS if l != "冬木教會" and l not in r["blocked_locations"]]
        if blockable:
            blk = random.choice(blockable); r["blocked_locations"].add(blk)
            add_log(code, f"🚧 第 {r['round_num']} 夜縮圈！據點「{blk}」已封鎖！", "phase")
    r["round_num"] += 1; r["phase"] = "day"
    avail = [l for l in LOCATIONS if l not in r["blocked_locations"]] or ["冬木教會"]
    for st in r["states"].values():
        if not st.alive: continue
        if st.has_mc("chaldea"): st.hp = min(st.max_hp, st.hp + 5)
        if st.has_natural_body: st.hp = min(st.max_hp, st.hp + 5)
        if st.has_mc("mage_assoc"): st.mp = min(st.max_mp, st.mp + 6)
        if st.location in r["blocked_locations"] or not st.fortified: st.location = None
        st.np_buff = st.escaped = st.gathered_intel = st.master_active = False
        st.night_action = None
        if st.master_cd > 0: st.master_cd -= 1
        if st.np_sealed_turns > 0: st.np_sealed_turns -= 1
        if st.is_ai and not st.location: st.location = random.choice(avail)
    add_log(code, f"☀️ 第 {r['round_num']} 回合早上開始！請選擇據點。", "phase")
    sync_room(code)

@app.route("/")
def index():
    return render_template("index.html", relic_pool=RELIC_POOL, relic_price=RELIC_PRICE)

@socketio.on("list_rooms")
def on_list_rooms(): emit_lobby_list()

@socketio.on("rejoin_room")
def on_rejoin_room(data):
    code, pid = (data.get("code") or "").strip().upper(), data.get("pid")
    r = ROOMS.get(code)
    if not r or not pid: return
    m = next((x for x in r["members"] if x["pid"] == pid), None)
    if m:
        m["sid"] = request.sid; SID_TO_ROOM[request.sid] = (code, pid)
        join_room(code); sync_room(code)

@socketio.on("create_room")
def on_create_room(data):
    name, pid, code = (data.get("name") or "無名御主").strip()[:16], data.get("pid") or request.sid, gen_code()
    ROOMS[code] = {
        "code": code, "host_pid": pid, "host_name": name,
        "members": [{"pid": pid, "name": name, "sid": request.sid, "is_ai": False, "relic": data.get("relic")}],
        "states": {}, "started": False, "phase": "lobby", "round_num": 1,
        "blocked_locations": set(), "elim_order": [], "duels": [],
        "logs": [{"text": f"🌸 {name} 開設了聖杯戰爭房間（房號：{code}）！", "kind": "phase"}],
    }
    SID_TO_ROOM[request.sid] = (code, pid); join_room(code)
    emit("joined_room", {"code": code, "pid": pid}); emit_lobby_list(); sync_room(code)

@socketio.on("join_room_req")
def on_join_room(data):
    code, name, pid = (data.get("code") or "").strip().upper(), (data.get("name") or "無名御主").strip()[:16], data.get("pid") or request.sid
    r = ROOMS.get(code)
    if not r or r["started"] or len(r["members"]) >= 7:
        return emit("error_msg", {"msg": "找不到該房間、已滿人或已開戰。"})
    existing = next((m for m in r["members"] if m["pid"] == pid), None)
    if existing: existing["sid"], existing["name"] = request.sid, name
    else:
        r["members"].append({"pid": pid, "name": name, "sid": request.sid, "is_ai": False, "relic": data.get("relic")})
        add_log(code, f"⚔️ {name} 加入了聖杯戰爭！", "info")
    SID_TO_ROOM[request.sid] = (code, pid); join_room(code)
    emit("joined_room", {"code": code, "pid": pid}); emit_lobby_list(); sync_room(code)

@socketio.on("add_ai")
def on_add_ai(data):
    code = data.get("code"); r = ROOMS.get(code)
    if not r or r["started"] or len(r["members"]) >= 7: return
    ai_name = f"AI御主・{random.choice(['阿爾法','貝塔','伽瑪','德爾塔','伊普西隆'])}"
    r["members"].append({"pid": f"AI_{gen_code()}", "name": ai_name, "sid": None, "is_ai": True, "relic": None})
    add_log(code, f"🤖 已加入 {ai_name}。", "info"); emit_lobby_list(); sync_room(code)

@socketio.on("start_game")
def on_start_game(data):
    code = data.get("code"); r = ROOMS.get(code)
    if not r or r["started"] or len(r["members"]) < 2:
        return emit("error_msg", {"msg": "至少需要 2 位御主才能開戰！"})
    pool = load_fgo_pool(); buckets = {}
    for s in pool: buckets.setdefault(s["class"], []).append(s)
    used_classes, masters = set(), random.sample(MASTER_POOL, len(r["members"]))
    r["started"], r["phase"] = True, "equip"
    for m, master_data in zip(r["members"], masters):
        avail_c = [c for c in buckets if c not in used_classes] or list(buckets.keys())
        chosen = random.choice(buckets[random.choice(avail_c)]).copy()
        used_classes.add(chosen["class"])
        if chosen.get("id"): chosen.update(fetch_servant_detail(chosen["id"], chosen["class"]))
        st = PlayerState(m["pid"], m["name"], m["sid"], m["is_ai"], chosen, master_data)
        if m["is_ai"]: st.mystic_code = random.choice(st.mystic_choices)
        r["states"][m["pid"]] = st
    add_log(code, "🧥 契約召喚完成！請選擇你的常駐魔術禮裝（三選一）。", "phase")
    emit_lobby_list(); sync_room(code)

@socketio.on("pick_mc")
def on_pick_mc(data):
    code, pid, mc_id = data.get("code"), data.get("pid"), data.get("mc_id")
    r = ROOMS.get(code)
    if not r or r["phase"] != "equip": return
    st = r["states"].get(pid)
    if not st or st.mystic_code: return
    chosen = next((x for x in st.mystic_choices if x["id"] == mc_id), None)
    if not chosen: return
    st.mystic_code = chosen
    if chosen["id"] == "royal_brand": st.max_mp += 10; st.mp = min(st.max_mp, st.mp + 10)
    if all(s.mystic_code for s in r["states"].values()):
        r["phase"] = "day"; avail = [l for l in LOCATIONS if l not in r["blocked_locations"]]
        for s in r["states"].values():
            if s.is_ai: s.location = random.choice(avail)
        add_log(code, "☀️ 第 1 回合早上開始！請選擇今晚要前往的據點。", "phase")
    sync_room(code)

@socketio.on("pick_loc")
def on_pick_loc(data):
    code, pid, loc = data.get("code"), data.get("pid"), data.get("loc")
    r = ROOMS.get(code)
    if not r or r["phase"] != "day": return
    st = r["states"].get(pid)
    if not st or not st.alive or (st.fortified and st.location): return
    st.location = loc; sync_room(code)
    if all(s.location for s in r["states"].values() if s.alive): advance_to_night(code)

@socketio.on("night_action")
def on_night_action(data):
    code, pid, act = data.get("code"), data.get("pid"), data.get("action")
    r = ROOMS.get(code)
    if not r or r["phase"] != "night": return
    st = r["states"].get(pid)
    if not st or not st.alive: return
    if act == "church_chat":
        st.night_action = "church_chat"
        hg, mg = (15, 20) if st.master["id"] == "kirei" else (7, 10)
        st.hp, st.mp = min(st.max_hp, st.hp + hg), min(st.max_mp, st.mp + mg)
        story = ai_text(KOTOMINE_PROMPT, f"請以言峰綺禮的口吻，在冬木教會昏暗的禮拜堂裡，為眼前的御主詳細講述從者「{st.true_name}」（職階：{st.servant_class}）的真實歷史或神話宿命（250～400 字）。", f"「……歡迎來到冬木聖教會。你身邊站著的那位，名為『{st.true_name}』。世人總愛傳頌英雄的榮光，卻很少有人願意掀開史書背面去看看被鮮血與背叛浸透的註腳。……愉悅吧，御主。」")
        emit("private_msg", {"title": f"🙏 神父聊天 (+{hg}HP / +{mg}MP)", "body": story})
    elif act == "church_quit":
        st.night_action, st.alive = "church_quit", False; r["elim_order"].append(st.pid)
        add_log(code, f"⛪ {st.name} 在冬木教會交出令咒退場。", "death")
    elif act == "scout":
        st.night_action = "scout"
        others = [s for s in r["states"].values() if s.alive and s.pid != pid]
        if others:
            t = random.choice(others)
            emit("private_msg", {"title": "🔭 夜間偵察", "body": f"你發現 {t.name} 今晚在「{t.location}」（職階偏向：{t.servant_class}）！"})
    else:
        st.night_action = act
        if act == "fortify": st.fortified = True
        elif act == "dismantle": st.fortified = False
    if not check_win(code): sync_room(code); maybe_resolve_night(code)

@socketio.on("gather_intel")
def on_gather_intel(data):
    code, pid = data.get("code"), data.get("pid")
    r = ROOMS.get(code); st = r["states"].get(pid) if r else None
    if not st or not st.alive or st.gathered_intel: return
    others = [s for s in r["states"].values() if s.alive and s.pid != pid]
    if not others: return
    st.gathered_intel = True; t = random.choice(others)
    past_hints = st.intel_history.get(t.pid, [])
    chosen_angle = random.choice(["生平的某個冷門轉折或失敗", "敵人或宿敵眼中的他/她", "一件象徵性的物品、色彩或數字", "死前的遺憾或結局後的傳聞", "一個與其身分相反的哲學悖論"])
    avoid_block = ("\n【禁止重複】以下是先前已給過的提示，絕對不能使用相同比喻、意象或句型：\n" + "\n".join(f"- {h}" for h in past_hints[-4:])) if past_hints else ""
    prompt = f"請針對 FGO 從者「{t.true_name}」（職階：{t.servant_class}），從「{chosen_angle}」寫一則**約 200～320 字的長篇華麗謎語**。禁止出現真名、職階、寶具名或武器名。{avoid_block}"
    fallback_pool = [
        "「🌸 哎呀哎呀，看來你很想知道對手藏在斗篷底下的秘密呢。我就從阿瓦隆的高塔上，稍微替你撥開一點夜霧吧。\n\n鏡中倒映的從來不是他／她真正的樣貌，而是被時代遺棄的影子。那雙曾經握緊信念的手，在無數次轉折與背叛後依舊踏入了冬木的夜晚。🎭 你能把這段倒影拼湊出正確的名字嗎？」",
        "「✨ 喔？想要偷看下一幕戲的劇本嗎？真拿你沒辦法，畢竟觀眾太早失去懸念也很無聊呢。\n\n試著翻開歷史書頁最不起眼的註腳吧——在那裡，藏著一場沒有任何觀眾鼓掌的落幕。🌸 仔細聆聽風裡的迴響，答案也許比你想像得更近喔。」",
    ]
    riddle = ai_text(MERLIN_PROMPT, prompt, random.choice([fb for fb in fallback_pool if fb not in past_hints] or fallback_pool))
    st.intel_history.setdefault(t.pid, []).append(riddle)
    emit("private_msg", {"title": f"🕵️ 情報謎語（關於 {t.name}）", "body": riddle}); sync_room(code)

@socketio.on("duel_move")
def on_duel_move(data):
    code, pid, did, move = data.get("code"), data.get("pid"), data.get("duel_id"), data.get("move")
    r = ROOMS.get(code)
    if not r: return
    d = next((x for x in r["duels"] if x["id"] == did and not x["resolved"]), None)
    if not d or pid not in (d["a"], d["b"]): return
    st = r["states"][pid]
    if move == "np" and st.mp < st.np_cost(): return emit("error_msg", {"msg": "魔力不足，無法解放寶具！"})
    d["choices"][pid] = move; maybe_resolve_duels(code)

@socketio.on("identify")
def on_identify(data):
    code, pid, target_pid, guess = data.get("code"), data.get("pid"), data.get("target_pid"), (data.get("guess") or "").strip()
    r = ROOMS.get(code)
    if not r or not guess: return
    caller, victim = r["states"].get(pid), r["states"].get(target_pid)
    if not caller or not victim or not caller.alive or not victim.alive or victim.revealed: return
    alias_map = {
        "阿爾托莉雅": ["亞瑟", "呆毛", "藍傻", "saber", "騎士王", "亞瑟王"], "吉爾伽美什": ["金閃閃", "閃閃", "英雄王", "gil"],
        "衛宮": ["紅a", "士郎", "弓兵", "衛宮士郎"], "庫・丘林": ["大狗", "庫夫林", "槍哥"],
        "赫拉克勒斯": ["b叔", "海格力斯", "大英雄"], "伊斯坎達爾": ["征服王", "大帝", "亞歷山大"],
        "山之翁": ["初代", "王哈", "王哈桑", "哈桑"], "梅林": ["花之魔術師", "舊梅", "偽冠位"],
        "斯卡哈": ["師匠", "影之國女王"], "莫德雷德": ["小莫", "莫仔"], "蘭斯洛特": ["長江", "蘭斯"], "艾梅洛閣下II": ["韋伯", "王妃", "二世"],
    }
    g, tn, npn = normalize_text(guess), normalize_text(victim.true_name), normalize_text(victim.np_name)
    alias_hit = any(any(normalize_text(a) in g or g in normalize_text(a) for a in aliases) for canon, aliases in alias_map.items() if normalize_text(canon) in tn or tn in normalize_text(canon))
    ok = alias_hit or (len(g) >= 2 and (g in tn or tn in g or (npn != "固有寶具" and (g in npn or npn in g)))) or difflib.SequenceMatcher(None, g, tn).ratio() >= 0.45 or (npn != "固有寶具" and difflib.SequenceMatcher(None, g, npn).ratio() >= 0.45)
    if ok:
        victim.revealed = True; dmg = 30 if caller.master["id"] in ("kirei", "elmelloi2") else 20
        victim.hp = max(0, victim.hp - dmg)
        add_log(code, f"🔍 真名看破成功！{caller.name} 識破了 {victim.name} 的從者正是 {victim.servant_class}・{victim.true_name}（-{dmg} HP）！", "win")
        if victim.hp <= 0: victim.alive = False; r["elim_order"].append(victim.pid)
    else:
        pen = (7 if caller.master["id"] == "kiritsugu" else 15) + (5 if victim.has_innocent_monster else 0)
        caller.hp = max(0, caller.hp - pen)
        add_log(code, f"❌ {caller.name} 真名看破猜錯，遭到反噬 -{pen} HP！", "combat")
        if caller.hp <= 0:
            caller.alive = False
            r["elim_order"].append(caller.pid)
    if not check_win(code):
        sync_room(code)

@socketio.on("use_seal")
def on_use_seal(data):
    code, pid, stype = data.get("code"), data.get("pid"), data.get("seal_type")
    r = ROOMS.get(code)
    st = r["states"].get(pid) if r else None
    if not st or not st.alive or st.command_seals <= 0:
        return
    st.command_seals -= 1
    if stype == "heal":
        st.hp = min(st.max_hp, st.hp + 40)
        msg = "回復 +40 HP"
    elif stype == "buff":
        st.np_buff = True
        msg = "本回合傷害翻倍"
    else:
        st.escaped = True
        msg = "本回合遭遇戰必逃成功"
    emit("private_msg", {"title": "🩸 令咒已發動", "body": f"{msg}（剩餘令咒：{st.command_seals}）"})
    sync_room(code)

@socketio.on("cast_master")
def on_cast_master(data):
    code, pid = data.get("code"), data.get("pid")
    r = ROOMS.get(code)
    st = r["states"].get(pid) if r else None
    if not st or not st.alive or r["phase"] != "day":
        return
    if st.master_cd > 0 or st.master_active:
        return emit("error_msg", {"msg": "御主魔術冷卻中，或本回合已發動過！"})
    m = st.master
    st.master_active = True
    st.master_cd = max(1, m["cd"] - (1 if st.has_mc("atlas") else 0))
    extra = ""
    if m["id"] == "illya":
        st.mp = min(st.max_mp, st.mp + 30)
        extra = f"\n→ 立刻回復 +30 MP"
    elif m["id"] == "kariya":
        st.hp, st.mp = max(1, st.hp - 12), min(st.max_mp, st.mp + 25)
        extra = "\n→ 自損 12 HP，獲 +25 MP"
    elif m["id"] == "ritsuka":
        st.mp = min(st.max_mp, st.mp + 15)
        extra = "\n→ 獲得攻擊力 +25% 並回復 +15 MP"
    elif m["id"] == "elmelloi2":
        st.mp = min(st.max_mp, st.mp + 15)
        others = [s for s in r["states"].values() if s.alive and s.pid != pid]
        if others:
            t = random.choice(others)
            extra = f"\n→ 回復 +15 MP\n🔎 解析對象：{t.name}（{t.rarity}★ {t.servant_class}）"
    emit("private_msg", {"title": f"🪄 發動御主魔術【{m['active_name']}】", "body": f"{m['active_desc']}{extra}"})
    sync_room(code)

@socketio.on("disconnect")
def on_disconnect():
    info = SID_TO_ROOM.pop(request.sid, None)
    if info:
        r = ROOMS.get(info[0])
        if r:
            for m in r["members"]:
                if m["pid"] == info[1]:
                    m["sid"] = None

if __name__ == "__main__":
    socketio.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>冬木市・聖杯戰爭｜Fate Holy Grail War</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Cinzel:wght@500;700&family=Noto+Serif+TC:wght@400;600;700&display=swap" rel="stylesheet" />
  <script src="https://cdn.socket.io/4.7.5/socket.io.min.js"></script>
  <style>
    :root { --bg: #08080c; --surface: rgba(14,14,20,0.92); --surface-2: rgba(22,20,28,0.95); --gold: #c8a96e; --gold-dim: #7d673f; --gold-bright: #e6cf9b; --crimson: #8f1d2c; --crimson-bright: #b8293d; --border: rgba(200,169,110,0.38); --text: #eae4d6; --muted: #9e9583; }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { font-family: "Noto Serif TC", "PMingLiU", serif; background: radial-gradient(ellipse at 50% -10%, rgba(143,29,44,0.22) 0%, transparent 55%), radial-gradient(circle at 80% 80%, rgba(200,169,110,0.06) 0%, transparent 45%), var(--bg); color: var(--text); min-height: 100vh; padding: 20px 14px 48px; letter-spacing: 0.03em; }
    .container { max-width: 960px; margin: 0 auto; position: relative; z-index: 2; }
    .magic-circle { position: fixed; top: 50%; left: 50%; width: 680px; height: 680px; transform: translate(-50%, -50%); border-radius: 50%; border: 1px solid rgba(200,169,110,0.07); pointer-events: none; z-index: 0; animation: spin 120s linear infinite; }
    .magic-circle::before, .magic-circle::after { content: ""; position: absolute; inset: 36px; border-radius: 50%; border: 1px dashed rgba(143,29,44,0.12); }
    .magic-circle::after { inset: 110px; border: 1px solid rgba(200,169,110,0.08); transform: rotate(45deg); border-radius: 4px; }
    @keyframes spin { from { transform: translate(-50%, -50%) rotate(0deg); } to { transform: translate(-50%, -50%) rotate(360deg); } }
    header { text-align: center; padding: 26px 0 24px; margin-bottom: 24px; border-bottom: 1px solid var(--gold-dim); position: relative; }
    header::after { content: "◆"; position: absolute; bottom: -9px; left: 50%; transform: translateX(-50%); background: var(--bg); padding: 0 10px; color: var(--gold); font-size: 0.85rem; }
    .en-sub { font-family: "Cinzel", serif; font-size: 0.78rem; letter-spacing: 0.35em; color: var(--gold); text-transform: uppercase; margin-bottom: 8px; }
    header h1 { font-size: 2rem; font-weight: 700; color: var(--gold-bright); letter-spacing: 0.22em; text-shadow: 0 0 18px rgba(200,169,110,0.25); }
    .chant { margin-top: 10px; color: var(--muted); font-size: 0.85rem; letter-spacing: 0.14em; }
    .panel { background: var(--surface); border: 1px solid var(--border); padding: 18px 20px; margin-bottom: 18px; position: relative; box-shadow: inset 0 0 0 1px rgba(200,169,110,0.08), 0 12px 30px rgba(0,0,0,0.55); }
    .panel::before, .panel::after { content: ""; position: absolute; width: 10px; height: 10px; border-color: var(--gold); border-style: solid; pointer-events: none; }
    .panel::before { top: -1px; left: -1px; border-width: 2px 0 0 2px; }
    .panel::after { bottom: -1px; right: -1px; border-width: 0 2px 2px 0; }
    .panel h2 { font-size: 1.05rem; color: var(--gold-bright); letter-spacing: 0.12em; border-bottom: 1px solid rgba(200,169,110,0.22); padding-bottom: 8px; margin-bottom: 14px; font-weight: 600; }
    .tab-bar { display: flex; gap: 8px; margin-bottom: 14px; border-bottom: 1px solid rgba(200,169,110,0.25); padding-bottom: 10px; }
    .tab-btn.active { background: var(--crimson); border-color: var(--gold-bright); color: #fff6e0; }
    .row { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
    .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 14px; }
    .grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; }
    input, select { background: #0c0b10; border: 1px solid var(--gold-dim); color: var(--text); padding: 10px 12px; font-family: "Noto Serif TC", serif; font-size: 0.94rem; outline: none; letter-spacing: 0.04em; }
    input:focus, select:focus { border-color: var(--gold-bright); }
    button { font-family: "Noto Serif TC", serif; border: 1px solid var(--gold-dim); background: #1a151b; color: var(--gold-bright); padding: 9px 16px; font-size: 0.92rem; font-weight: 600; letter-spacing: 0.08em; cursor: pointer; transition: background 0.15s, border-color 0.15s, transform 0.08s; }
    button:hover { background: #271f29; border-color: var(--gold-bright); }
    button:active { transform: scale(0.98); }
    button:disabled { opacity: 0.38; cursor: not-allowed; }
    .btn-crimson { background: var(--crimson); border-color: var(--gold); color: #f7ebd2; }
    .btn-crimson:hover { background: var(--crimson-bright); }
    .btn-gold { background: linear-gradient(180deg, #8a6d3b 0%, #5c4622 100%); border-color: var(--gold-bright); color: #fff6e0; }
    .btn-dark { background: #121218; border-color: rgba(200,169,110,0.3); color: var(--muted); }
    .tag { display: inline-block; padding: 2px 9px; border: 1px solid var(--gold-dim); background: #111018; color: var(--gold); font-size: 0.78rem; letter-spacing: 0.06em; }
    .tag-crimson { border-color: var(--crimson-bright); color: #f2b6bd; background: rgba(143,29,44,0.25); }
    .portrait-wrap { display: flex; gap: 16px; align-items: flex-start; margin-bottom: 12px; }
    .servant-art { width: 118px; height: 168px; object-fit: cover; border: 1px solid var(--gold); padding: 2px; background: #0a090d; flex-shrink: 0; }
    .master-avatar { width: 52px; height: 52px; object-fit: cover; border: 1px solid var(--crimson-bright); background: #0a090d; flex-shrink: 0; }
    .master-badge-avatar { width: 52px; height: 52px; border: 1px solid var(--crimson-bright); background: linear-gradient(135deg, #2b0f18 0%, #12101a 100%); color: var(--gold-bright); display: flex; align-items: center; justify-content: center; font-weight: 700; font-size: 1.2rem; flex-shrink: 0; }
    .face-icon { width: 40px; height: 40px; object-fit: cover; border: 1px solid var(--gold-dim); background: #0a090d; flex-shrink: 0; }
    .stats-grid { display: grid; grid-template-columns: repeat(6, 1fr); gap: 6px; margin: 12px 0; text-align: center; }
    @media (max-width: 600px) { .stats-grid { grid-template-columns: repeat(3, 1fr); } }
    .stat-box { background: var(--surface-2); border: 1px solid rgba(200,169,110,0.28); padding: 7px 4px; }
    .stat-box .lbl { font-size: 0.72rem; color: var(--muted); }
    .stat-box .val { font-family: "Cinzel", serif; font-size: 1.05rem; font-weight: 700; color: var(--gold-bright); margin-top: 2px; }
    .bar-wrap { background: #0b0a0e; border: 1px solid rgba(200,169,110,0.25); height: 9px; overflow: hidden; margin-top: 4px; }
    .bar-hp { background: linear-gradient(90deg, #5d1420, #b8293d); height: 100%; }
    .bar-mp { background: linear-gradient(90deg, #1d3557, #4a7db0); height: 100%; }
    .item-box { background: var(--surface-2); border: 1px solid rgba(200,169,110,0.22); padding: 10px 12px; margin-bottom: 8px; font-size: 0.9rem; }
    .item-box.dead { opacity: 0.42; text-decoration: line-through; }
    .log-box { background: #0a0a0f; border: 1px solid rgba(200,169,110,0.24); padding: 10px 12px; max-height: 250px; overflow-y: auto; font-size: 0.87rem; line-height: 1.65; }
    .log-line { margin-bottom: 6px; border-bottom: 1px solid rgba(200,169,110,0.08); padding-bottom: 4px; }
    .log-phase { color: var(--gold-bright); font-weight: 600; }
    .log-combat { color: #e28d96; }
    .log-death { color: #e05a6d; font-weight: 700; }
    .log-win { color: var(--gold); font-weight: 700; }
    .mc-card { background: var(--surface-2); border: 1px solid var(--gold-dim); padding: 12px; cursor: pointer; }
    .mc-card:hover { border-color: var(--gold-bright); background: #241e27; }
    .room-pill { display: flex; justify-content: space-between; align-items: center; background: var(--surface-2); border: 1px solid rgba(200,169,110,0.25); padding: 10px 14px; margin-bottom: 8px; }
    .small { font-size: 0.82rem; color: var(--muted); }
    .hidden { display: none !important; }
    .modal-bg { position: fixed; inset: 0; background: rgba(0,0,0,0.82); display: flex; align-items: center; justify-content: center; padding: 16px; z-index: 99; }
    .modal { background: #100f15; border: 1px solid var(--gold); padding: 20px 22px; max-width: 480px; width: 100%; max-height: 85vh; overflow-y: auto; box-shadow: 0 0 30px rgba(0,0,0,0.8); }
    .modal h3 { color: var(--gold-bright); margin-bottom: 10px; letter-spacing: 0.08em; }
    .modal p { line-height: 1.75; font-size: 0.94rem; margin-bottom: 16px; white-space: pre-wrap; }
  </style>
</head>
<body>
<div class="magic-circle"></div>
<div class="container">
  <header>
    <div class="en-sub">Fate / Holy Grail War</div>
    <h1>冬木市・聖杯戰爭</h1>
    <div class="chant">── 盈滿吧、盈滿吧、盈滿吧。宣告汝身聽吾號令，吾命與汝劍同在。 ──</div>
  </header>

  <section id="lobby-screen">
    <div class="panel">
      <h2>I. 御主契約與召喚儀式</h2>
      <div class="row" style="margin-bottom: 14px;">
        <input id="player-name" type="text" placeholder="請刻下御主之名" maxlength="16" style="flex:1; min-width:180px;" />
        <span class="tag">魔力稜鏡：<span id="prism-count">100</span></span>
        <select id="relic-select" onchange="selectedRelic = this.value">
          <option value="">不攜帶聖遺物</option>
        </select>
      </div>
      <div class="row">
        <button class="btn-crimson" onclick="createRoom()">開啟儀式（建立房間）</button>
        <input id="join-code" type="text" placeholder="4 碼房號" maxlength="4" style="width:120px; text-transform:uppercase; text-align:center;" />
        <button class="btn-gold" onclick="joinRoom()">應召入局</button>
        <button class="btn-dark" onclick="toggleShop()">聖遺物工房</button>
      </div>
    </div>
    <div id="shop-card" class="panel hidden">
      <h2>II. 達文西工房・聖遺物清單（{{ relic_price }} 稜鏡）</h2>
      <div id="shop-list" class="grid-2"></div>
    </div>
    <div class="panel">
      <h2>III. 觀測中的聖杯戰爭</h2>
      <div id="room-list"><p class="small">此刻冬木市寂靜無聲。建立房間，成為第一位立下契約的御主吧。</p></div>
    </div>
  </section>

  <section id="game-screen" class="hidden">
    <div class="panel">
      <div class="row" style="justify-content: space-between;">
        <div class="row">
          <span class="tag">結界編號：<b id="room-code">----</b></span>
          <span class="tag tag-crimson" id="phase-badge">待機中</span>
          <span class="tag" id="round-badge">第 1 夜</span>
        </div>
        <button class="btn-dark" onclick="copyRoomLink()">複製房號</button>
      </div>
    </div>

    <div id="waiting-panel" class="panel hidden">
      <h2>已入座之御主（2～7 騎）</h2>
      <div id="member-list" style="margin-bottom:12px;"></div>
      <div class="row">
        <button class="btn-dark" onclick="addAI()">召喚人造御主（AI）</button>
        <button id="start-btn" class="btn-crimson" onclick="startGame()">正式開戰</button>
      </div>
    </div>

    <div id="equip-panel" class="panel hidden">
      <h2>開戰準備・擇定魔術禮裝（三選一）</h2>
      <div id="mc-choices" class="grid-3"></div>
    </div>

    <div id="me-panel" class="panel hidden">
      <div class="tab-bar">
        <button id="tab-servant" class="tab-btn active" onclick="switchMeTab('servant')">⚔️ 吾之從者</button>
        <button id="tab-master" class="tab-btn" onclick="switchMeTab('master')">🧙 查看御主</button>
      </div>
      <div id="me-info"></div>
      <div id="me-master-info" class="hidden"></div>
    </div>

    <div id="duel-panel" class="panel hidden" style="border-color: var(--crimson-bright);">
      <h2 id="duel-title">夜間遭遇戰</h2>
      <p id="duel-desc" style="margin-bottom:12px;"></p>
      <div id="duel-btns" class="row">
        <button class="btn-crimson" onclick="sendDuel('strike')">強攻 (-5 MP)</button>
        <button class="btn-crimson" onclick="sendDuel('counter')">反擊 (-5 MP)</button>
        <button class="btn-crimson" onclick="sendDuel('ambush')">突襲 (-5 MP)</button>
        <button class="btn-gold" onclick="sendDuel('np')">解放寶具</button>
        <button class="btn-dark" onclick="sendDuel('flee')">撤退</button>
      </div>
    </div>

    <div id="day-panel" class="panel hidden">
      <h2>白晝行動・據點部署與情報</h2>
      <p class="small" style="margin-bottom:10px;">擇定今夜前往之靈地（全員部署完畢後將自動入夜）：</p>
      <div id="loc-btns" class="row" style="margin-bottom:14px;"></div>
      <div class="row" style="margin-bottom:12px;">
        <button class="btn-gold" id="master-btn" onclick="castMaster()">🪄 發動御主魔術</button>
        <button class="btn-gold" id="intel-btn" onclick="gatherIntel()">蒐集情報</button>
        <button class="btn-crimson" onclick="useSeal('heal')">令咒：回復 +40 HP</button>
        <button class="btn-crimson" onclick="useSeal('buff')">令咒：傷害 ×2</button>
        <button class="btn-crimson" onclick="useSeal('esc')">令咒：強制撤離</button>
      </div>
      <div class="row">
        <select id="id-target"></select>
        <input id="id-guess" type="text" placeholder="輸入真名、外號或寶具名" style="flex:1; min-width:160px;" />
        <button class="btn-crimson" onclick="sendIdentify()">真名看破</button>
      </div>
    </div>

    <div id="night-panel" class="panel hidden">
      <h2>黑夜行動・指令下達</h2>
      <div id="night-btns" class="row"></div>
    </div>

    <div class="grid-2">
      <div class="panel"><h2>參戰御主現況</h2><div id="players-list"></div></div>
      <div class="panel"><h2>戰局紀錄</h2><div id="log-box" class="log-box"></div></div>
    </div>
  </section>
</div>

<div id="modal-bg" class="modal-bg hidden" onclick="closeModal()">
  <div class="modal" onclick="event.stopPropagation()">
    <h3 id="modal-title">通知</h3>
    <p id="modal-body"></p>
    <button class="btn-gold" onclick="closeModal()">確認</button>
  </div>
</div>
<script>
  const RELIC_POOL = {{ relic_pool | tojson }};
  const RELIC_PRICE = {{ relic_price }};
  const socket = io({
    transports: ["websocket", "polling"],
    reconnection: true,
    reconnectionAttempts: 10
  });

  let myPid = localStorage.getItem("hgw_pid");
  if (!myPid) { myPid = "P_" + Math.random().toString(36).slice(2, 10); localStorage.setItem("hgw_pid", myPid); }
  let myName = localStorage.getItem("hgw_name") || "";
  let prisms = parseInt(localStorage.getItem("hgw_prisms") || "100", 10);
  let ownedRelics = JSON.parse(localStorage.getItem("hgw_relics") || "[]");
  let selectedRelic = "";
  let currentRoom = null;
  let currentDuelId = null;
  let activeMeTab = "servant";

  function switchMeTab(tab) {
    activeMeTab = tab;
    document.getElementById("tab-servant").classList.toggle("active", tab === "servant");
    document.getElementById("tab-master").classList.toggle("active", tab === "master");
    document.getElementById("me-info").classList.toggle("hidden", tab !== "servant");
    document.getElementById("me-master-info").classList.toggle("hidden", tab !== "master");
  }

  document.getElementById("player-name").value = myName;
  document.getElementById("prism-count").textContent = prisms;

  function saveLocal() {
    localStorage.setItem("hgw_name", myName);
    localStorage.setItem("hgw_prisms", String(prisms));
    localStorage.setItem("hgw_relics", JSON.stringify(ownedRelics));
    document.getElementById("prism-count").textContent = prisms;
  }

  function renderRelicSelect() {
    const sel = document.getElementById("relic-select");
    if (!sel) return;
    sel.innerHTML = `<option value="">不攜帶聖遺物</option>` +
      RELIC_POOL.filter(r => ownedRelics.includes(r.id)).map(r => `<option value="${r.id}" ${selectedRelic === r.id ? 'selected' : ''}>🔮 ${r.name}</option>`).join("");
  }
  renderRelicSelect();

  function showModal(title, body) { document.getElementById("modal-title").textContent = title; document.getElementById("modal-body").textContent = body; document.getElementById("modal-bg").classList.remove("hidden"); }
  function closeModal() { document.getElementById("modal-bg").classList.add("hidden"); }
  function toggleShop() { const el = document.getElementById("shop-card"); el.classList.toggle("hidden"); if (!el.classList.contains("hidden")) renderShop(); }

  function renderShop() {
    const wrap = document.getElementById("shop-list"); wrap.innerHTML = "";
    RELIC_POOL.forEach(r => {
      const owned = ownedRelics.includes(r.id);
      const div = document.createElement("div"); div.className = "item-box";
      div.innerHTML = `<b style="color:var(--gold-bright)">${r.name}</b><div class="small" style="margin:4px 0 8px;">${r.desc}</div>`;
      const btn = document.createElement("button");
      btn.textContent = owned ? "已持有" : `購入（${RELIC_PRICE} 稜鏡）`; btn.disabled = owned; btn.className = owned ? "btn-dark" : "btn-gold";
      btn.onclick = () => {
        if (prisms < RELIC_PRICE) return showModal("魔力稜鏡不足", `需要 ${RELIC_PRICE} 稜鏡，目前持有 ${prisms}。`);
        prisms -= RELIC_PRICE; ownedRelics.push(r.id); saveLocal(); renderShop(); renderRelicSelect();
        showModal("契約聖遺物入手", `已購入：${r.name}\n可於上方下拉選單選擇攜帶！`);
      };
      div.appendChild(btn); wrap.appendChild(div);
    });
  }

  function getName() { const v = document.getElementById("player-name").value.trim(); if (v) { myName = v; saveLocal(); } return myName || "無名御主"; }
  function createRoom() { socket.emit("create_room", { name: getName(), pid: myPid, relic: selectedRelic || null }); }
  function joinRoom(codeOverride) { const code = (codeOverride || document.getElementById("join-code").value || "").trim().toUpperCase(); if (!code) return showModal("提示", "請輸入 4 碼結界房號。"); socket.emit("join_room_req", { code, name: getName(), pid: myPid, relic: selectedRelic || null }); }
  function addAI() { socket.emit("add_ai", { code: currentRoom }); }
  function startGame() { socket.emit("start_game", { code: currentRoom }); }
  function pickMC(mcId) { document.getElementById("equip-panel").classList.add("hidden"); socket.emit("pick_mc", { code: currentRoom, pid: myPid, mc_id: mcId }); }
  function pickLoc(loc) { socket.emit("pick_loc", { code: currentRoom, pid: myPid, loc }); }
  function nightAct(action) { socket.emit("night_action", { code: currentRoom, pid: myPid, action }); }
  function gatherIntel() { socket.emit("gather_intel", { code: currentRoom, pid: myPid }); }
  function castMaster() { socket.emit("cast_master", { code: currentRoom, pid: myPid }); }
  function useSeal(seal_type) { socket.emit("use_seal", { code: currentRoom, pid: myPid, seal_type }); }
  function sendDuel(move) { socket.emit("duel_move", { code: currentRoom, pid: myPid, duel_id: currentDuelId, move }); }
  function sendIdentify() { const target_pid = document.getElementById("id-target").value, guess = document.getElementById("id-guess").value.trim(); if (!target_pid || !guess) return showModal("提示", "請選擇目標並輸入推測之真名。"); socket.emit("identify", { code: currentRoom, pid: myPid, target_pid, guess }); document.getElementById("id-guess").value = ""; }
  function copyRoomLink() { navigator.clipboard?.writeText(currentRoom); showModal("已複製房號", `結界房號：${currentRoom}\n將網址與房號交予盟友即可應召入局。`); }

  socket.on("connect", () => {
    socket.emit("list_rooms");
    if (currentRoom) socket.emit("rejoin_room", { code: currentRoom, pid: myPid });
  });
  socket.on("error_msg", d => showModal("提示", d.msg));
  socket.on("private_msg", d => showModal(d.title, d.body));

  socket.on("lobby_list", d => {
    const box = document.getElementById("room-list");
    box.innerHTML = d.rooms.length ? d.rooms.map(r => `<div class="room-pill"><div><b style="color:var(--gold-bright)">${r.code}</b>｜房主：${r.host}｜${r.count}/7 騎</div><button class="btn-gold" onclick="joinRoom('${r.code}')">入局</button></div>`).join("") : `<p class="small">此刻冬木市寂靜無聲。建立房間，成為第一位立下契約的御主吧。</p>`;
  });

  socket.on("joined_room", d => {
    currentRoom = d.code;
    document.getElementById("lobby-screen").classList.add("hidden");
    document.getElementById("game-screen").classList.remove("hidden");
    document.getElementById("room-code").textContent = d.code;
  });

  socket.on("game_over", d => {
    const meR = d.rewards[myPid];
    if (meR) { prisms += meR.gain; saveLocal(); showModal("聖杯戰爭・終局", `${d.winner_text}\n\n名次：第 ${meR.rank} 名\n獲得魔力稜鏡：+${meR.gain}（總計 ${prisms}）`); }
    else showModal("聖杯戰爭・終局", d.winner_text);
  });

  socket.on("room_state", st => {
    const phaseMap = { lobby: "待機中", equip: "禮裝擇定", day: "白晝", night: "黑夜", combat: "遭遇戰", ended: "終局" };
    document.getElementById("phase-badge").textContent = phaseMap[st.phase] || st.phase;
    document.getElementById("round-badge").textContent = `第 ${st.round_num} 回合`;
    const show = (id, cond) => document.getElementById(id).classList.toggle("hidden", !cond);
    show("waiting-panel", st.phase === "lobby"); show("equip-panel", st.phase === "equip" && st.me && !st.me.mystic_code);
    show("me-panel", !!st.me); show("day-panel", st.phase === "day" && st.me && st.me.alive);
    show("night-panel", st.phase === "night" && st.me && st.me.alive); show("duel-panel", !!st.duel);

    if (st.phase === "lobby") document.getElementById("member-list").innerHTML = st.members.map((m, i) => `<div class="item-box">${i+1}. ${m.name} ${m.is_ai ? '<span class="tag">AI</span>' : ''}</div>`).join("");

    if (st.me) {
      const m = st.me, stars = "★".repeat(m.rarity);
      const artHtml = m.art_url ? `<img class="servant-art" src="${m.art_url}" alt="${m.true_name}" />` : "";
      const masterImgHtml = m.master.img ? `<img class="master-avatar" src="${m.master.img}" alt="${m.master.name}" onerror="this.outerHTML='<div class=\\'master-badge-avatar\\'>${m.master.name.charAt(0)}</div>'" />` : `<div class="master-badge-avatar">${m.master.name.charAt(0)}</div>`;

      document.getElementById("me-info").innerHTML = `
        <div class="portrait-wrap">${artHtml}<div style="flex:1; min-width:0;"><div class="row" style="margin-bottom:8px;">${masterImgHtml}<div><b style="color:var(--gold-bright); font-size:1.05rem;">${stars} ${m.servant_class}・${m.true_name}</b><br/><span class="tag">御主：${m.master.name}</span> ${m.mystic_code ? `<span class="tag">禮裝：${m.mystic_code.name}</span>` : ""} <span class="tag tag-crimson">令咒：${m.seals}</span></div></div><div class="small">寶具：《${m.np_name}》〔${m.np_target_type}〕｜消費 MP ${m.np_cost}｜ATK ${m.atk_max}（×${m.atk_mult}）</div><div class="small" style="margin-top:4px;">保有技能：${m.skill_names.length ? m.skill_names.join("、") : "（無）"}</div><div class="small">特殊技能：${m.special_skills.length ? m.special_skills.join("、") : "無"}</div></div></div>
        <div class="stats-grid"><div class="stat-box"><div class="lbl">筋力</div><div class="val">${m.str_rank}</div></div><div class="stat-box"><div class="lbl">耐久</div><div class="val">${m.end_rank}</div></div><div class="stat-box"><div class="lbl">敏捷</div><div class="val">${m.agi_rank}</div></div><div class="stat-box"><div class="lbl">魔力</div><div class="val">${m.mana_rank}</div></div><div class="stat-box"><div class="lbl">幸運</div><div class="val">${m.luck}</div></div><div class="stat-box"><div class="lbl">寶具</div><div class="val">${m.np_rank}</div></div></div>
        <div class="grid-2" style="margin-top:8px;"><div><div class="small">HP ${m.hp} / ${m.max_hp}</div><div class="bar-wrap"><div class="bar-hp" style="width:${Math.round(m.hp/m.max_hp*100)}%"></div></div></div><div><div class="small">MP ${m.mp} / ${m.max_mp}</div><div class="bar-wrap"><div class="bar-mp" style="width:${Math.round(m.mp/m.max_mp*100)}%"></div></div></div></div>
        <div class="small" style="margin-top:8px;">目前據點：<b style="color:var(--gold)">${m.location || "尚未部署"}</b> ${m.fortified ? "〔已加固〕" : ""}｜爆擊率 ${m.luck_crit}%｜撤退率 ${m.escape_rate}%</div>`;

      document.getElementById("me-master-info").innerHTML = `<div class="portrait-wrap">${masterImgHtml}<div style="flex:1; min-width:0;"><b style="color:var(--gold-bright); font-size:1.15rem;">${m.master.name}</b><div class="small" style="margin:4px 0 8px;">出處：${m.master.series}</div><div class="row" style="margin-bottom:10px;"><span class="tag tag-crimson">剩餘令咒：${m.seals} 劃</span><span class="tag">魔力上限：${m.max_mp} MP</span>${m.mystic_code ? `<span class="tag">禮裝：${m.mystic_code.name}</span>` : ""}</div><div class="item-box"><div><b style="color:var(--gold-bright)">🔹 被動【${m.master.passive_name}】</b></div><div class="small" style="margin-top:4px;">${m.master.passive_desc}</div></div><div class="item-box"><div><b style="color:var(--gold-bright)">🪄 主動【${m.master.active_name}】</b>（冷卻 ${m.master.cd} 回合）</div><div class="small" style="margin-top:4px;">${m.master.active_desc}</div><div class="small" style="margin-top:6px; color:${m.master_cd > 0 ? '#e28d96' : '#81c784'};">狀態：${m.master_active ? '本回合已啟動' : (m.master_cd > 0 ? `冷卻中（剩餘 ${m.master_cd} 回合）` : '✨ 就緒可發動')}</div></div></div></div>`;
      switchMeTab(activeMeTab);

      if (st.phase === "equip" && !m.mystic_code) document.getElementById("mc-choices").innerHTML = m.mystic_choices.map(mc => `<div class="mc-card" onclick="pickMC('${mc.id}')"><b style="color:var(--gold-bright)">${mc.name}</b><div class="small" style="margin-top:6px;">${mc.desc}</div></div>`).join("");
      if (st.phase === "day") {
        document.getElementById("loc-btns").innerHTML = st.avail_locs.map(loc => `<button class="${m.location === loc ? 'btn-gold' : 'btn-dark'}" ${m.fortified ? 'disabled' : ''} onclick="pickLoc('${loc}')">${loc}</button>`).join("");
        document.getElementById("intel-btn").disabled = m.gathered_intel;
        const mBtn = document.getElementById("master-btn"); if (mBtn) mBtn.disabled = m.master_cd > 0 || m.master_active;
        document.getElementById("id-target").innerHTML = st.players.filter(p => p.alive && p.pid !== myPid && !p.revealed).map(p => `<option value="${p.pid}">${p.name}</option>`).join("");
      }
      if (st.phase === "night") {
        const inChurch = m.location === "冬木教會" && st.church_safe;
        document.getElementById("night-btns").innerHTML = inChurch
          ? `<button class="btn-gold" ${m.night_action ? 'disabled' : ''} onclick="nightAct('church_chat')">與神父言談</button><button class="btn-crimson" ${m.night_action ? 'disabled' : ''} onclick="nightAct('church_quit')">棄權退場</button>`
          : `<button class="btn-crimson" ${m.night_action ? 'disabled' : ''} onclick="nightAct('fight')">迎戰警戒</button><button onclick="nightAct('rest')">休整調息</button><button class="btn-dark" ${m.night_action ? 'disabled' : ''} onclick="nightAct('flee')">逢敵撤退</button><button class="btn-gold" ${m.night_action ? 'disabled' : ''} onclick="nightAct('scout')">夜間偵察</button><button class="btn-gold" ${m.night_action ? 'disabled' : ''} onclick="nightAct('fortify')">加固陣地</button>${m.fortified ? `<button class="btn-crimson" ${m.night_action ? 'disabled' : ''} onclick="nightAct('dismantle')">拆除陣地</button>` : ""}`;
      }
    }

    if (st.duel) {
      currentDuelId = st.duel.id;
      document.getElementById("duel-title").textContent = `夜間遭遇戰｜${st.duel.loc}`;
      document.getElementById("duel-desc").textContent = st.duel.picked ? `已下達指令，靜候 ${st.duel.opp_name} 行動……` : `遭遇對象：${st.duel.opp_name}（HP ${st.duel.opp_hp} / MP ${st.duel.opp_mp}），請秘密決定行動：`;
      document.querySelectorAll("#duel-btns button").forEach(b => b.disabled = st.duel.picked);
    }

    document.getElementById("players-list").innerHTML = st.players.map(p => `<div class="item-box ${p.alive ? '' : 'dead'}" style="display:flex; align-items:center; gap:10px;">${p.face_url ? `<img class="face-icon" src="${p.face_url}" alt="" />` : ""}<div style="flex:1;"><b style="color:var(--gold-bright)">${p.name}</b> ${p.is_ai ? '<span class="tag">AI</span>' : ''}｜御主：${p.master_name} ${p.fortified ? '〔固〕' : ''}<div class="small">HP ${p.hp}/${p.max_hp}｜MP ${p.mp}/${p.max_mp}｜令咒 ${p.seals}｜${p.true_name ? `${p.servant_class}・${p.true_name}` : '真名隱匿'}</div></div></div>`).join("");
    const lb = document.getElementById("log-box"); lb.innerHTML = st.logs.map(l => `<div class="log-line log-${l.kind}">${l.text}</div>`).join(""); lb.scrollTop = lb.scrollHeight;
  });

  socket.on("log", l => { const lb = document.getElementById("log-box"); if (!lb) return; const div = document.createElement("div"); div.className = `log-line log-${l.kind}`; div.textContent = l.text; lb.appendChild(div); lb.scrollTop = lb.scrollHeight; });
</script>
</body>
</html>
