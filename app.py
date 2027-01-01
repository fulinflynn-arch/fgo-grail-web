import os
import json
import random
import string
import difflib
import hashlib
import threading
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from flask import Flask, render_template, request
from flask_socketio import SocketIO, emit, join_room, leave_room
from google import genai
from google.genai import types

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "merlin-avalon-holy-grail-2026")
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="eventlet", ping_timeout=20, ping_interval=10)

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
MODEL_CANDIDATES = [
    os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite"),
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
]
ai_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

# ==========================================
# V3.0 / V3.1 平衡紅線集中常數（內測後可直接改這裡）
# ==========================================
V3_MAX_AP = 3
V3_MAX_EXTRA_FLAT_DMG = 45   # 單回合額外固定傷害上限
V3_MAX_DR = 0.70             # 總減傷上限（最多減免 70%，至少受 30% 傷害）
V3_MAX_FLEE = 0.90           # 一般逃跑率上限（切嗣主動 100% 除外）
V3_MIN_NP_COST = 15          # 寶具最低 MP 消耗下限
V3_KILL_REWARD_HP = 10       # 基礎淘汰回氣 HP
V3_KILL_REWARD_MP = 10       # 基礎淘汰回氣 MP

BOND_LEVELS = [
    (20, 5, "靈魂共鳴"),
    (12, 4, "摯友"),
    (7,  3, "信賴"),
    (3,  2, "默契"),
    (0,  1, "初見"),
]

def get_bond_level(points: int) -> tuple[int, str]:
    for threshold, lv, title in BOND_LEVELS:
        if points >= threshold:
            return lv, title
    return 1, "初見"

V3_COMMON_AP_ACTIONS = {
    "bond":   {"name": "交流／磨合",   "ap": 1, "hp_cost": 0,  "mp_cost": 0,  "limit_per_turn": 1},
    "supply": {"name": "魔力供給",     "ap": 1, "hp_cost": 12, "mp_cost": 0,  "limit_per_turn": 1},
    "scan":   {"name": "據點探測",     "ap": 1, "hp_cost": 0,  "mp_cost": 5,  "limit_per_turn": 3},
    "evade":  {"name": "戰術撤離準備", "ap": 1, "hp_cost": 0,  "mp_cost": 0,  "limit_per_turn": 1},
    "heal":   {"name": "緊急治癒",     "ap": 2, "hp_cost": 0,  "mp_cost": 15, "limit_per_turn": 1},
    "jam":    {"name": "魔術干擾",     "ap": 2, "hp_cost": 0,  "mp_cost": 10, "limit_per_turn": 1},
}

MASTER_SKILL_QUOTES = {
    "蒼崎青子": "好好看著吧，這就是第五魔法的殘響——",
    "久遠寺有珠": "夜晚是童話的時間。醒來吧，橋之巨人。",
    "靜希草十郎": "雖然不太懂魔術……但這一下，應該有用。",
    "蒼崎橙子": "人偶只要還沒壞，就能一直重來。",
    "韋伯・維爾維特": "讓我好好計算一下勝率……我們不會輸的！",
    "艾梅洛閣下II": "把情報連起來，答案只有一個。",
    "遠坂凜": "這顆寶石，可是花了我十年積蓄啊！",
    "遠坂時臣": "時機已到，保持優雅。",
    "衛宮士郎": "只要是為了守護，我會盡力而為！",
    "衛宮切嗣": "這就是所謂的……戰術。",
    "伊莉雅絲菲爾": "銀絲啊，替我好好綁住他喔！",
    "肯尼斯": "讓你見識一下，何謂正統的魔術禮裝。",
    "間桐雁夜": "這點痛苦……算不了什麼！",
    "間桐櫻": "……全部，都交給影子吞噬吧。",
    "巴澤特": "正面分出勝負吧。",
    "言峰綺禮": "愉悅吧，少年。",
    "獅子劫界離": "別小看老派的魔術師啊。",
    "達尼克・普雷斯頓・千界樹": "千界樹的榮耀，不容玷污。",
    "天草四郎時貞": "這就是……救濟全人類之光。",
    "藤丸立香": "迦勒底禮裝，啟動！",
    "基什塔利亞・沃戴姆": "仰望星空吧，這就是神代的大魔術。",
    "岸波白野": "這場戰鬥的數據，我都記下來了。",
    "弗拉特・埃斯卡爾朵斯": "好像不小心搞大了呢，嘿嘿！",
    "吉爾伽美什〔賢王〕": "打開天眼吧，烏魯克的未來盡在吾掌中。",
    "愛麗絲菲爾": "願阿瓦隆的微光，能守護你到最後。",
    "葛木宗一郎": "……開始吧。我會用自己的方式，結束這場戰鬥。",
    "沙條綾香": "我雖然不是什麼厲害的魔術師……但至少，我不會在這裡放棄！",
}

MASTER_AP_ACTIONS = {
    "蒼崎青子":                 {"id": "aoko_load",        "name": "魔彈裝填",       "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "久遠寺有珠":               {"id": "alice_ploy",       "name": "Ploy 警戒",      "ap": 2, "mp_cost": 0,  "hp_cost": 0},
    "靜希草十郎":               {"id": "soujuurou_breath", "name": "深山的呼吸",     "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "蒼崎橙子":                 {"id": "touko_repair",     "name": "備用人偶檢修",   "ap": 2, "mp_cost": 25, "hp_cost": 0},
    "韋伯・維爾維特":           {"id": "waver_notes",      "name": "戰術筆記",       "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "艾梅洛閣下II":             {"id": "elmelloi_deduce",  "name": "戰術推演",       "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "遠坂凜":                   {"id": "rin_jewel",        "name": "寶石魔術・準備", "ap": 2, "mp_cost": 0,  "hp_cost": 10},
    "遠坂時臣":                 {"id": "tokiomi_poise",    "name": "優雅的餘裕",     "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "衛宮士郎":                 {"id": "shirou_proj",      "name": "投影・備品",     "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "衛宮切嗣":                 {"id": "kiri_snipe",       "name": "狙擊準備",       "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "伊莉雅絲菲爾":             {"id": "illya_sync",       "name": "魔力同調",       "ap": 1, "mp_cost": 0,  "hp_cost": 15},
    "肯尼斯":                   {"id": "kayneth_shield",   "name": "月靈髓液・防幕", "ap": 2, "mp_cost": 0,  "hp_cost": 0},
    "間桐雁夜":                 {"id": "kariya_worm",      "name": "刻印蟲榨取",     "ap": 1, "mp_cost": 0,  "hp_cost": 12},
    "間桐櫻":                   {"id": "sakura_drain",     "name": "影子汲取",       "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "巴澤特":                   {"id": "bazett_rune",      "name": "符文拳護體",     "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "言峰綺禮":                 {"id": "kirei_keys",       "name": "黑鍵警戒",       "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "獅子劫界離":               {"id": "sisigou_bone",     "name": "死靈魔術・殘骸", "ap": 2, "mp_cost": 15, "hp_cost": 0},
    "達尼克・普雷斯頓・千界樹": {"id": "darnic_supply",    "name": "家族的調度",     "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "天草四郎時貞":             {"id": "amakusa_pray",     "name": "教會的祈禱",     "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "藤丸立香":                 {"id": "ritsuka_cheer",    "name": "禮裝應援",       "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "基什塔利亞・沃戴姆":       {"id": "wodime_star",      "name": "星辰魔術・觀測", "ap": 2, "mp_cost": 10, "hp_cost": 0},
    "岸波白野":                 {"id": "hakuno_info",      "name": "情報整合",       "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "弗拉特・埃斯卡爾朵斯":     {"id": "flat_hack",        "name": "魔術暴走・改寫", "ap": 2, "mp_cost": 0,  "hp_cost": 0},
    "吉爾伽美什〔賢王〕":       {"id": "casgil_vault",     "name": "王室庫藏・調度", "ap": 2, "mp_cost": 0,  "hp_cost": 0},
    "愛麗絲菲爾":               {"id": "irisviel_heal",    "name": "銀線治癒",       "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "沙條綾香":                 {"id": "ayaka_evade",      "name": "危機迴避",       "ap": 1, "mp_cost": 0,  "hp_cost": 0},
}

MASTER_AP_ACTIONS_2 = {
    "遠坂凜":                   {"id": "rin_dual_charge",   "name": "雙重魔力充填",   "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "遠坂時臣":                 {"id": "tokiomi_resonance", "name": "魔術禮裝共鳴",   "ap": 2, "mp_cost": 10, "hp_cost": 0},
    "衛宮士郎":                 {"id": "shirou_blade",      "name": "理想之刃・淬鍊", "ap": 1, "mp_cost": 0,  "hp_cost": 8},
    "衛宮切嗣":                 {"id": "kiri_origin",       "name": "起源彈校準",     "ap": 2, "mp_cost": 12, "hp_cost": 0},
    "伊莉雅絲菲爾":             {"id": "illya_ruby_pray",   "name": "紅寶石祈願",     "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "肯尼斯":                   {"id": "kayneth_repack",    "name": "禮裝重組",       "ap": 1, "mp_cost": 10, "hp_cost": 0},
    "間桐雁夜":                 {"id": "kariya_overdrive",  "name": "狂氣壓榨",       "ap": 1, "mp_cost": 0,  "hp_cost": 10},
    "間桐櫻":                   {"id": "sakura_eclipse",    "name": "闇影侵蝕",       "ap": 2, "mp_cost": 12, "hp_cost": 0},
    "巴澤特":                   {"id": "bazett_rune_guard", "name": "盧恩反制陣",     "ap": 1, "mp_cost": 8,  "hp_cost": 0},
    "言峰綺禮":                 {"id": "kirei_gauge",       "name": "愉悅的測算",     "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "獅子劫界離":               {"id": "sisigou_reclaim",   "name": "魂魄回收",       "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "達尼克・普雷斯頓・千界樹": {"id": "darnic_bloodline",  "name": "血脈共鳴",       "ap": 2, "mp_cost": 0,  "hp_cost": 10},
    "天草四郎時貞":             {"id": "amakusa_salvation", "name": "救濟宣告",       "ap": 2, "mp_cost": 15, "hp_cost": 0},
    "藤丸立香":                 {"id": "ritsuka_resonance", "name": "令咒共鳴",       "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "基什塔利亞・沃戴姆":       {"id": "wodime_eclipse",    "name": "異星天象",       "ap": 2, "mp_cost": 15, "hp_cost": 0},
    "岸波白野":                 {"id": "hakuno_backup",     "name": "靈子備份",       "ap": 1, "mp_cost": 10, "hp_cost": 0},
    "弗拉特・埃斯卡爾朵斯":     {"id": "flat_invert",       "name": "逆轉術式",       "ap": 1, "mp_cost": 8,  "hp_cost": 0},
    "艾梅洛閣下II":             {"id": "elmelloi_lecture",  "name": "教室講評",       "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "吉爾伽美什〔賢王〕":       {"id": "casgil_edict",      "name": "賢王敕令",       "ap": 2, "mp_cost": 10, "hp_cost": 0},
    "蒼崎青子":                 {"id": "aoko_blue_flash",   "name": "藍之殘光",       "ap": 2, "mp_cost": 15, "hp_cost": 0},
    "久遠寺有珠":               {"id": "alice_prologue",    "name": "童話序章",       "ap": 1, "mp_cost": 10, "hp_cost": 0},
    "靜希草十郎":               {"id": "soujuurou_wind",    "name": "山風步法",       "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "蒼崎橙子":                 {"id": "touko_seal_crest",  "name": "魔導刻印・封存", "ap": 1, "mp_cost": 10, "hp_cost": 0},
    "韋伯・維爾維特":           {"id": "waver_memo",        "name": "軍師備忘",       "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "愛麗絲菲爾":               {"id": "irisviel_vessel",   "name": "聖杯之器・過載", "ap": 2, "mp_cost": 0,  "hp_cost": 10},
    "沙條綾香":                 {"id": "ayaka_belief",      "name": "真實的信念",     "ap": 2, "mp_cost": 10, "hp_cost": 0},
}

KUZUKI_AP_ACTIONS = {
    "kuzuki_srv_ap1":  {"id": "kuzuki_srv_ap1",  "name": "背後掩護",     "ap": 1, "mp_cost": 0,  "hp_cost": 0},
    "kuzuki_srv_ap2":  {"id": "kuzuki_srv_ap2",  "name": "無拍子・牽制", "ap": 2, "mp_cost": 12, "hp_cost": 0},
    "kuzuki_self_ap1": {"id": "kuzuki_self_ap1", "name": "強化魔術",     "ap": 1, "mp_cost": 10, "hp_cost": 0},
    "kuzuki_self_ap2": {"id": "kuzuki_self_ap2", "name": "蛇・架勢",     "ap": 2, "mp_cost": 0,  "hp_cost": 12},
}

# === 製作者專屬帳號設定 ===
CREATOR_CODE = os.environ.get("CREATOR_CODE", "FYK-GOLD-2026").strip().upper()
CREATOR_PW = os.environ.get("CREATOR_PW", "avalon2026").strip()
CREATOR_TITLE = "【聖杯管理人】"

# === Upstash Redis 雲端引繼碼設定 ===
UPSTASH_URL = os.environ.get("UPSTASH_REDIS_REST_URL", "").rstrip("/")
UPSTASH_TOKEN = os.environ.get("UPSTASH_REDIS_REST_TOKEN", "")
LOCAL_ACCOUNTS: dict[str, dict] = {}

def _hash_pw(pw: str) -> str:
    return hashlib.sha256(f"fuyuki-salt:{pw}".encode("utf-8")).hexdigest()

def _db_get_account(code: str) -> dict | None:
    key = f"grail_acc:{code.upper()}"
    if UPSTASH_URL and UPSTASH_TOKEN:
        try:
            req = urllib.request.Request(
                f"{UPSTASH_URL}/get/{urllib.parse.quote(key)}",
                headers={"Authorization": f"Bearer {UPSTASH_TOKEN}"}
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                raw = data.get("result")
                return json.loads(raw) if raw else None
        except Exception as e:
            print(f"[Upstash GET Error] {e}", flush=True)
            return None
    return LOCAL_ACCOUNTS.get(key)

def _db_set_account(code: str, payload: dict) -> bool:
    key = f"grail_acc:{code.upper()}"
    val_str = json.dumps(payload, ensure_ascii=False)
    if UPSTASH_URL and UPSTASH_TOKEN:
        try:
            body = json.dumps(["SET", key, val_str]).encode("utf-8")
            req = urllib.request.Request(
                UPSTASH_URL,
                data=body,
                headers={"Authorization": f"Bearer {UPSTASH_TOKEN}", "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                return resp.status == 200
        except Exception as e:
            print(f"[Upstash SET Error] {e}", flush=True)
            return False
    LOCAL_ACCOUNTS[key] = payload
    return True

def _gen_transfer_code() -> str:
    p1 = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
    p2 = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
    return f"FYK-{p1}-{p2}"

ALL_TITLES = [
    "【見習御主】", "【初陣的御主】", "【魔術協會的常客】", "【時鐘塔的講師】",
    "【根源的追求者】", "【歷戰的魔術師】", "【冬木的生存者】", "【常勝之王】",
    "【冠位御主】", "【聖杯的寵兒】", "【秘匿觀測者】", "【冠位情報師】",
    "【千里眼・EX】", "【梅林的真傳】", "【英靈召喚師】", "【迦勒底的紀錄者】",
    "【命定的契約者】", "【2027 迎春御主】", CREATOR_TITLE,
]

def _compute_title(wins: int, games: int, reveals: int, is_creator: bool = False, dex_cnt: int = 0, bond_cnt: int = 0) -> str:
    if is_creator: return CREATOR_TITLE
    if wins >= 35: return "【聖杯的寵兒】"
    if wins >= 20: return "【冠位御主】"
    if reveals >= 50: return "【梅林的真傳】"
    if wins >= 10: return "【常勝之王】"
    if reveals >= 30: return "【千里眼・EX】"
    if games >= 50: return "【根源的追求者】"
    if wins >= 5: return "【冬木的生存者】"
    if reveals >= 15: return "【冠位情報師】"
    if dex_cnt >= 30: return "【迦勒底的紀錄者】"
    if games >= 25: return "【時鐘塔的講師】"
    if wins >= 3: return "【歷戰的魔術師】"
    if reveals >= 5: return "【秘匿觀測者】"
    if bond_cnt >= 3: return "【命定的契約者】"
    if dex_cnt >= 10: return "【英靈召喚師】"
    if games >= 10: return "【魔術協會的常客】"
    if games >= 1: return "【初陣的御主】"
    return "【見習御主】"

MERLIN_PROMPT = """你現在是《Fate/Grand Order》的冠位魔術師「梅林（Merlin）」，也是這場《聖杯戰爭》的監督者。
【任務目標】
你正在給玩家「情報」的謎語線索，用來猜出敵對從者的真名。
【風格與硬性要求】
- 保持梅林優雅、愛看熱鬧、偶爾帶 🌸、✨、🎭 的口吻。
- 必須針對該從者真實的歷史、神話、傳說或 FGO 設定，只給出「1 條」具體且可推理的謎語線索（絕對不要一次給 2 條或 3 條）。
- 長度控制在 40～80 字，簡潔有力。
- 不要使用 **粗體** 符號（純文字顯示）。
- 絕對不能直接寫出：從者真名、寶具全名。"""

MERLIN_STORY_PROMPT = """你現在是《Fate/Grand Order》的冠位魔術師「梅林（Merlin）」，也是這場《聖杯戰爭》的監督者。
【任務目標】
目前場上所有敵對從者的真名都已被識破，不需要再出謎語了。請用梅林優雅又帶點戲謔、愛看熱鬧的口吻（偶爾帶 🌸、✨、🎭），講述一則指定從者或御主的有趣歷史／神話軼聞、FGO 小故事或性格反差。
- 可以直接提及從者真名或御主名字。
- 長度控制在 120～180 字，生動有趣。
- 不要使用 **粗體** 符號（純文字顯示）。"""

KOTOMINE_PROMPT = """你現在是聖教會的神父「言峰綺禮（Kotomine Kirei）」，負責接待進入教會避難的御主。
- 冷靜、低沉、充滿哲理與宗教氣息，偶爾說「愉悅吧」。
- 每次講述從者的歷史／神話宿命時，寫成約 250～400 字的長篇敘事。
- 不要使用 **粗體** 符號（純文字顯示）。"""

SERVANT_BOND_PROMPT = """你現在是《Fate/Grand Order》的從者「{servant_name}」（職階：{servant_class}）。
你的御主（玩家稱呼：{master_name}）剛剛在白晝的據點中與你交流、磨合感情。
請以符合該從者原作個性與語氣的方式，說一句簡短的回應（約 30～60 字）。
- 不要使用 **粗體** 符號（純文字顯示）。
- 可以使用引號「」包住台詞，可適度加一點動作或神態描寫。"""

WEATHER_POOL = {
    "clear":     {"name": "晴朗之夜", "desc": "魔力流通穩定，無特殊環境效果。"},
    "fog":       {"name": "濃霧之夜", "desc": "早/夜偵察易受濃霧干擾（艾梅洛閣下II／靜希草十郎／領域外生命無視）；Assassin 傷害 +15%。"},
    "mud":       {"name": "黑泥湧動", "desc": "休整回復減半、全傷 +15%；偵察額外感應目標 HP 區間／是否加固。"},
    "dry":       {"name": "魔力枯竭", "desc": "寶具消耗 MP +15；早上情報額外 +5 MP，夜偵察可看穿目標 MP。"},
    "fireworks": {"name": "除夕煙火", "desc": "煙火映照冬木夜空：遭遇戰傷害 +10%，夜間偵察干擾率 +15%。"},
    "snow":      {"name": "初雪瑞兆", "desc": "瑞雪兆豐年：休整額外 +5 HP，白晝進入時額外 +5 MP。"},
}

SERVANT_RIVALRIES = [
    ("阿爾托莉雅", "莫德雷德", "⚔️【父與子】「父王！今日便在此分出勝負吧！」", 10, 10),
    ("阿爾托莉雅", "吉爾伽美什", "👑【王與王】「雜修，你的劍光倒是有點意思。」", 5, 10),
    ("吉爾伽美什", "恩奇都", "⛓️【天之鎖的共鳴】「吾友啊，終於能與你盡情一戰了！」", 10, 10),
    ("衛宮", "吉爾伽美什", "🗡️【贗品與正主】「這裡有足夠的武器嗎，英雄王？」", 10, 5),
    ("迦爾納", "阿周那", "🔥【宿命的兄弟】「來吧，阿周那！」「……這次不會再遲疑了，迦爾納！」", 10, 10),
    ("庫・丘林", "斯卡哈", "⚡【師徒的槍鋒】「師父，手下留情啊！」「還差得遠呢，弟子。」", 5, 15),
    ("諸葛孔明", "司馬懿", "📜【五丈原的餘暉】「沒想到在這裡還能再見到你，仲達。」", 8, 8),
    ("織田信長", "沖田", "🔥【幕末與戰國】「哇啊啊！又是那個會噴火的傢伙！」", 10, 10),
]

RELIC_PRICE = 100
RELIC_POOL = [
    {"id": "avalon", "name": "阿瓦隆的殘片", "desc": "提高召喚各種「阿爾托莉雅・潘德拉剛」系從者的機率", "keywords": ["阿爾托莉雅", "阿爾托利亞"]},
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
    {"id": "jeanne_banner", "name": "奧爾良的焦黑旗幟", "desc": "提高召喚「貞德」系從者的機率（含 Ruler／Avenger）", "keywords": ["貞德"]},
    {"id": "shinsengumi_haori", "name": "誠字羽織的袖口", "desc": "提高召喚「新選組（沖田／土方／齋藤）」相關從者的機率", "keywords": ["沖田", "土方", "齋藤", "山南"]},
    {"id": "honnoji_ash", "name": "本能寺的焦木餘燼", "desc": "提高召喚「織田信長／戰國」相關從者的機率", "keywords": ["織田信長", "信長", "森長可", "茶茶"]},
    {"id": "heian_katana", "name": "安綱的斷刃", "desc": "提高召喚「源賴光／坂田金時／酒吞／茨木」相關從者的機率", "keywords": ["源賴光", "坂田金時", "酒吞童子", "茨木童子", "渡邊綱"]},
    {"id": "three_kingdoms_seal", "name": "玉璽的裂角", "desc": "提高召喚「三國／中華」相關從者的機率", "keywords": ["諸葛孔明", "司馬懿", "呂布", "項羽", "虞美人", "始皇帝", "李書文"]},
    {"id": "enkidu_clay", "name": "烏魯克的粘土塊", "desc": "提高召喚「恩奇都／伊什塔爾／埃列什基伽勒」相關從者的機率", "keywords": ["恩奇都", "伊什塔爾", "埃列什基伽勒"]},
    {"id": "nero_rose", "name": "黃金劇場的玫瑰", "desc": "提高召喚「尼祿／羅馬」相關從者的機率", "keywords": ["尼祿", "羅慕路斯", "凱撒", "卡利古拉"]},
    {"id": "tamamo_mirror", "name": "碎裂的八咫鏡", "desc": "提高召喚「玉藻前／刑部姬／蘆屋道滿」相關從者的機率", "keywords": ["玉藻前", "蘆屋道滿", "刑部姬"]},
    {"id": "moriarty_bullets", "name": "刻有數式的子彈", "desc": "提高召喚「莫里亞蒂／福爾摩斯」相關從者的機率", "keywords": ["莫里亞蒂", "福爾摩斯"]},
    {"id": "dantes_spoon", "name": "伊夫堡的鏽蝕湯匙", "desc": "提高召喚「巖窟王／伯爵」相關從者的機率", "keywords": ["巖窟王", "愛德蒙", "伯爵"]},
    {"id": "tamamo_vitch_card", "name": "阿瓦隆的妖精契約書", "desc": "提高召喚「摩根／妖精騎士」相關從者的機率", "keywords": ["摩根", "巴格斯特", "梅柳齊娜", "巴班・希"]},
    {"id": "arjuna_bowstring", "name": "炎神的弓弦", "desc": "提高召喚「阿周那／印度神話」相關從者的機率", "keywords": ["阿周那", "迦爾納", "羅摩", "迦摩"]},
]

BOND_RELICS = [
    {"id": "bond_tokiomi_gil",   "name": "【羈絆聖遺物】臣屬的黃金酒杯",   "price": 300, "master_id": "tokiomi",    "keywords": ["吉爾伽美什"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「遠坂時臣 × 吉爾伽美什」組合出現機率（55%）。"},
    {"id": "bond_shirou_artoria","name": "【羈絆聖遺物】阿瓦隆的鞘",       "price": 300, "master_id": "shirou",     "keywords": ["阿爾托莉雅", "阿爾托利亞"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「衛宮士郎 × 阿爾托莉雅」組合出現機率（55%）。"},
    {"id": "bond_kariya_lancelot","name": "【羈絆聖遺物】狂亂的黑鐵鎧片",  "price": 300, "master_id": "kariya",     "keywords": ["蘭斯洛特"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「間桐雁夜 × 蘭斯洛特」組合出現機率（55%）。"},
    {"id": "bond_kirei_gil",     "name": "【羈絆聖遺物】愉悅的紅葡萄酒",   "price": 300, "master_id": "kirei",      "keywords": ["吉爾伽美什"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「言峰綺禮 × 吉爾伽美什」組合出現機率（55%）。"},
    {"id": "bond_bazett_cu",     "name": "【羈絆聖遺物】凱爾特的盧恩石",   "price": 300, "master_id": "bazett",     "keywords": ["庫・丘林", "庫夫林"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「巴澤特 × 庫・丘林」組合出現機率（55%）。"},
    {"id": "bond_rin_emiya",     "name": "【羈絆聖遺物】宿命的紅寶石墜",   "price": 300, "master_id": "rin",        "keywords": ["衛宮"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「遠坂凜 × 衛宮」組合出現機率（55%）。"},
    {"id": "bond_kiri_artoria",  "name": "【羈絆聖遺物】背道的灰燼誓約",   "price": 300, "master_id": "kiritsugu",  "keywords": ["阿爾托莉雅", "阿爾托利亞"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「衛宮切嗣 × 阿爾托莉雅」組合出現機率（55%）。"},
    {"id": "bond_kiri_emiya",    "name": "【羈絆聖遺物】褪色的正義子彈",   "price": 300, "master_id": "kiritsugu",  "keywords": ["衛宮"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「衛宮切嗣 × 衛宮」組合出現機率（55%）。"},
    {"id": "bond_illya_herc",    "name": "【羈絆聖遺物】冰原的銀絲吊飾",   "price": 300, "master_id": "illya",      "keywords": ["赫拉克勒斯"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「伊莉雅絲菲爾 × 赫拉克勒斯」組合出現機率（55%）。"},
    {"id": "bond_kayneth_diarm", "name": "【羈絆聖遺物】雙槍的誓言徽章",   "price": 300, "master_id": "kayneth",    "keywords": ["迪爾姆德"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「肯尼斯 × 迪爾姆德」組合出現機率（55%）。"},
    {"id": "bond_sakura_medusa", "name": "【羈絆聖遺物】紫花的絲帶",       "price": 300, "master_id": "sakura",     "keywords": ["美杜莎"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「間桐櫻 × 美杜莎」組合出現機率（55%）。"},
    {"id": "bond_sakura_mato",   "name": "【羈絆聖遺物】黑聖杯的碎鏡",     "price": 300, "master_id": "sakura",     "keywords": ["間桐"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「間桐櫻 × 間桐」系從者出現機率（55%）。"},
    {"id": "bond_sisigou_mod",   "name": "【羈絆聖遺物】叛逆的香菸盒",     "price": 300, "master_id": "sisigou",    "keywords": ["莫德雷德"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「獅子劫界離 × 莫德雷德」組合出現機率（55%）。"},
    {"id": "bond_darnic_vlad",   "name": "【羈絆聖遺物】千界樹的黑冠",     "price": 300, "master_id": "darnic",     "keywords": ["弗拉德"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「達尼克 × 弗拉德」組合出現機率（55%）。"},
    {"id": "bond_amakusa_semi",  "name": "【羈絆聖遺物】空中庭園的鴿羽",   "price": 300, "master_id": "amakusa",    "keywords": ["塞米拉米斯"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「天草四郎時貞 × 塞米拉米斯」組合出現機率（55%）。"},
    {"id": "bond_ritsuka_mash",  "name": "【羈絆聖遺物】圓桌的十字盾徽",   "price": 300, "master_id": "ritsuka",    "keywords": ["瑪修"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「藤丸立香 × 瑪修」組合出現機率（55%）。"},
    {"id": "bond_ritsuka_merlin","name": "【羈絆聖遺物】阿瓦隆的惡作劇花", "price": 300, "master_id": "ritsuka",    "keywords": ["梅林"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「藤丸立香 × 梅林」組合出現機率（55%）。"},
    {"id": "bond_wodime_caenis", "name": "【羈絆聖遺物】天體的海神三叉戟", "price": 300, "master_id": "wodime",     "keywords": ["凱尼斯"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「基什塔利亞 × 凱尼斯」組合出現機率（55%）。"},
    {"id": "bond_hakuno_nero",   "name": "【羈絆聖遺物】黃金劇場的薔薇",   "price": 300, "master_id": "hakuno",     "keywords": ["尼祿"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「岸波白野 × 尼祿」組合出現機率（55%）。"},
    {"id": "bond_hakuno_tamamo", "name": "【羈絆聖遺物】良妻的稻荷鈴",     "price": 300, "master_id": "hakuno",     "keywords": ["玉藻前"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「岸波白野 × 玉藻前」組合出現機率（55%）。"},
    {"id": "bond_flat_jack",     "name": "【羈絆聖遺物】規則外的霧刃",     "price": 300, "master_id": "flat",       "keywords": ["開膛手傑克"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「弗拉特 × 開膛手傑克」組合出現機率（55%）。"},
    {"id": "bond_flat_zhuge",    "name": "【羈絆聖遺物】師生的胃藥罐",     "price": 300, "master_id": "flat",       "keywords": ["諸葛孔明"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「弗拉特 × 諸葛孔明」組合出現機率（55%）。"},
    {"id": "bond_waver_iskandar","name": "【羈絆聖遺物】征服王的戰袍角",   "price": 300, "master_id": "elmelloi2",  "keywords": ["伊斯坎達爾", "亞歷山大"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「艾梅洛閣下II × 伊斯坎達爾」組合出現機率（55%）。"},
    {"id": "bond_waver_gray",    "name": "【羈絆聖遺物】倫敦的守墓兜帽",   "price": 300, "master_id": "elmelloi2",  "keywords": ["格蕾"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「艾梅洛閣下II × 格蕾」組合出現機率（55%）。"},
    {"id": "bond_gil_enkidu",    "name": "【羈絆聖遺物】烏魯克的泥板",     "price": 300, "master_id": "gil_master", "keywords": ["恩奇都"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「吉爾伽美什〔賢王〕 × 恩奇都」組合出現機率（55%）。"},
    {"id": "bond_gil_gil",       "name": "【羈絆聖遺物】王的鏡像碎片",     "price": 300, "master_id": "gil_master", "keywords": ["吉爾伽美什"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「吉爾伽美什〔賢王〕 × 吉爾伽美什」組合出現機率（55%）。"},
    {"id": "bond_irisviel_artoria", "name": "【羈絆聖遺物】冬之聖女的銀戒", "price": 300, "master_id": "irisviel", "keywords": ["阿爾托莉雅", "阿爾托利亞"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「愛麗絲菲爾 × 阿爾托莉雅」組合出現機率（55%）。"},
    {"id": "bond_irisviel_emiya",   "name": "【羈絆聖遺物】雪原的祈禱圍巾", "price": 300, "master_id": "irisviel", "keywords": ["衛宮"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「愛麗絲菲爾 × 衛宮」組合出現機率（55%）。"},
    {"id": "bond_touko_shiki",      "name": "【羈絆聖遺物】伽藍之堂的眼鏡", "price": 300, "master_id": "touko",    "keywords": ["兩儀式"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「蒼崎橙子 × 兩儀式」組合出現機率（55%）。"},
    {"id": "bond_kuzuki_medea_lily", "name": "【羈絆聖遺物】科爾基斯的純白花飾", "price": 300, "master_id": "kuzuki", "keywords": ["美狄亞"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「葛木宗一郎 × 美狄亞〔Lily〕」組合出現機率（55%）。"},
    {"id": "bond_ayaka_richard",     "name": "【羈絆聖遺物】獅心王的斷劍鞘",     "price": 300, "master_id": "ayaka_sf", "keywords": ["理查", "理查一世"], "servant_rate": 0.55, "master_rate": 0.55, "desc": "提高「沙條綾香 × 理查一世」組合出現機率（55%）。"},
]

RELIC_POOL.extend(BOND_RELICS)

def _all_relic_ids() -> list[str]:
    return [r["id"] for r in RELIC_POOL]

MYSTIC_CODE_POOL = [
    {"id": "chaldea", "name": "迦勒底制服", "desc": "每回合進入早上自動回復 +5 HP。"},
    {"id": "mage_assoc", "name": "魔術協會制服", "desc": "每回合進入早上回復 +4 MP；休整（Rest）額外回復 +10 MP。"},
    {"id": "arctic", "name": "極地用迦勒底制服", "desc": "所有遭遇戰普攻與攻擊寶具傷害 +10%。"},
    {"id": "atlas", "name": "阿特拉斯院制服", "desc": "御主主動魔術冷卻上限 -1（最低 1）；每場 1 次受控場寶具封印或鎖定逃跑時自動解除並回 +10 MP。"},
    {"id": "plugsuit", "name": "斷片制服（戰鬥服）", "desc": "猜拳克制成功時，倍率由 x1.5 提升為 x1.7。"},
    {"id": "moon_back", "name": "月之背面的記憶", "desc": "攻擊寶具 +12%；輔助寶具額外 +10 HP；控場寶具 +5 固定傷並吸取 5 MP。"},
    {"id": "tropical", "name": "華麗的夏裝（熱帶）", "desc": "遭遇戰逃跑成功率 +15%（上限 90%；受控場寶具鎖定逃跑時無效）。"},
    {"id": "fifth_true", "name": "第五真說要素環境用", "desc": "受到任何攻擊的傷害固定 -5（最低扣 1）；每場 1 次免疫御主主動技的固定傷害。"},
    {"id": "new_year", "name": "新年禮服", "desc": "蒐集情報額外 +5 MP，真名看破猜錯反噬 -5 HP。"},
    {"id": "royal_brand", "name": "王室品牌", "desc": "開局最大 MP 上限 +10，遭遇戰基礎傷害 +8。"},
    {"id": "frag_2004", "name": "2004年的碎片", "desc": "每場 1 次戰鬥續行（HP 歸零時以 10 HP 存活）；寶具消耗 MP -5。"},
]

# V3.0 全 27 位御主池（新增葛木宗一郎、沙條綾香並平衡校準）
MASTER_POOL = [
    {"id": "rin", "name": "遠坂凜", "series": "Fate/stay night", "img": "/static/masters/rin.png", "passive_name": "才女的魔術迴路", "passive_desc": "最大 MP 上限 +25，且每回合白晝額外自然回魔 +5 MP。", "active_name": "寶石爆破", "active_desc": "本回合遭遇戰額外造成 +25 固定傷害。", "cd": 3},
    {"id": "tokiomi", "name": "遠坂時臣", "series": "Fate/Zero", "img": "/static/masters/tokiomi.png", "passive_name": "大局觀", "passive_desc": "每次蒐集情報額外回復 +10 MP；真名看破成功傷害 +10（共 30）。", "active_name": "寶石魔術・多重詠唱", "active_desc": "本回合遭遇戰無視猜拳克制不利（至少 1.0 倍），並追加 +15 固定傷害。", "cd": 3},
    {"id": "shirou", "name": "衛宮士郎", "series": "Fate/stay night", "img": "/static/masters/shirou.png", "passive_name": "投影・強化", "passive_desc": "遭遇戰普通攻擊基礎傷害 +12%，且加固／破壞時額外回 +5 HP。", "active_name": "熾天覆七重圓環", "active_desc": "下一次遭遇戰受到的傷害降低至 35%。", "cd": 4},
    {"id": "kiritsugu", "name": "衛宮切嗣", "series": "Fate/Zero", "img": "/static/masters/kiritsugu.png", "passive_name": "切斷與結合", "passive_desc": "對 Caster 或已加固陣地傷害 +20%；真名看破失敗只扣 7 HP。", "active_name": "固有時御・二倍速", "active_desc": "本回合逃跑成功率 100%；迎戰則普通攻擊 +25%。", "cd": 3},
    {"id": "illya", "name": "伊莉雅絲菲爾", "series": "Fate/stay night", "img": "/static/masters/illya.png", "passive_name": "愛因茲貝倫的魔術迴路", "passive_desc": "最大 MP 上限 +20；休整（Rest）時額外回復 +12 MP。", "active_name": "銀絲的束縛", "active_desc": "消耗 10 MP，封印對手寶具 1 回合，並讓自身減傷 25%。", "cd": 3},
    {"id": "kayneth", "name": "肯尼斯", "series": "Fate/Zero", "img": "/static/masters/kayneth.png", "passive_name": "月靈髓液・自動警戒", "passive_desc": "處於「已加固陣地」時，受到攻擊必定反彈 10 點固定傷害。", "active_name": "月靈髓液・自動防禦", "active_desc": "下一場遭遇戰減傷 55%。", "cd": 4},
    {"id": "kariya", "name": "間桐雁夜", "series": "Fate/Zero", "img": "/static/masters/kariya.png", "passive_name": "以命換魔", "passive_desc": "解放寶具消耗 MP 減少 15。", "active_name": "血肉代償", "active_desc": "自損 12 HP，獲 +25 MP 與本回合攻擊 +25%。", "cd": 3},
    {"id": "sakura", "name": "間桐櫻", "series": "Fate/stay night", "img": "/static/masters/sakura.png", "passive_name": "黑聖杯的餘波", "passive_desc": "造成傷害時額外吸取對手 5 MP 並回 5 HP。", "active_name": "影之吞噬", "active_desc": "命中後額外吸取對手 15 MP 並封印其下回合寶具。", "cd": 3},
    {"id": "bazett", "name": "巴澤特", "series": "Fate/hollow ataraxia", "img": "/static/masters/bazett.png", "passive_name": "傳承保菌者", "passive_desc": "選擇「反擊」獲勝或平手時傷害 +30%，且選擇「反擊」時額外獲得 10% 減傷。", "active_name": "逆光劍（Fragarach）", "active_desc": "對手解放攻擊寶具時反制造成 28 固定傷害。", "cd": 4},
    {"id": "kirei", "name": "言峰綺禮", "series": "Fate/stay night", "img": "/static/masters/kirei.png", "passive_name": "愉悅的監督者", "passive_desc": "教會聊天回復翻倍，真名看破動搖傷害 +10；猜錯時少扣 5 HP。", "active_name": "黑鍵・八極拳", "active_desc": "本回合遭遇戰額外造成 +20 固定傷害。", "cd": 3},
    {"id": "sisigou", "name": "獅子劫界離", "series": "Fate/Apocrypha", "img": "/static/masters/sisigou.png", "passive_name": "死靈魔術師", "passive_desc": "【多人局】淘汰對手時回復 +20 HP / +20 MP。\n【單挑局】進入白晝時自動獲得對手 1 條輕量情報，且真名看破猜錯反噬降至 8 HP。", "active_name": "死靈・散彈爆破", "active_desc": "追加 +20 傷害並震碎對方加固陣地。", "cd": 3},
    {"id": "darnic", "name": "達尼克・普雷斯頓・千界樹", "series": "Fate/Apocrypha", "img": "/static/masters/darnic.png", "passive_name": "千界樹的執念", "passive_desc": "自身 HP 低於 50% 時，遭遇戰傷害 +15%，且休整回復 HP 額外 +10。", "active_name": "吸血鬼的殘響", "active_desc": "本回合遭遇戰命中敵人時，額外奪取對手 15 HP / 10 MP 回復自身。", "cd": 4},
    {"id": "amakusa", "name": "天草四郎時貞", "series": "Fate/Apocrypha", "img": "/static/masters/amakusa.png", "passive_name": "洗禮詠唱", "passive_desc": "受真名看破傷害減半；30% 避開夜間偵察。", "active_name": "雙腕・零次集束", "active_desc": "無視猜拳克制；未遇敵則額外 +15HP/+15MP。", "cd": 4},
    {"id": "ritsuka", "name": "藤丸立香", "series": "Fate/Grand Order", "img": "/static/masters/ritsuka.png", "passive_name": "迦勒底的羈絆", "passive_desc": "休整與神父聊天回復量額外 +5HP/+5MP。", "active_name": "決戰用禮裝・全體強化", "active_desc": "本回合攻擊 +25% 並回 +15 MP。", "cd": 3},
    {"id": "wodime", "name": "基什塔利亞・沃戴姆", "series": "Fate/Grand Order", "img": "/static/masters/wodime.png", "passive_name": "天體科領隊", "passive_desc": "夜間偵察無視 Assassin 氣息遮斷，且必定成功並額外回 +8 MP。", "active_name": "流星一條", "active_desc": "本回合遭遇戰追加 +30 固定傷害。", "cd": 4},
    {"id": "hakuno", "name": "岸波白野", "series": "Fate/EXTRA", "img": "/static/masters/hakuno.png", "passive_name": "月之解析", "passive_desc": "遭遇戰後自動解析對手 MP 與千里眼/陣地作成。", "active_name": "禮裝切換・緊急迴避", "active_desc": "本回合遭遇戰減傷 50%。", "cd": 3},
    {"id": "flat", "name": "弗拉特・埃斯卡爾朵斯", "series": "Fate/strange Fake", "img": "/static/masters/flat.png", "passive_name": "規則外天才", "passive_desc": "情報時 35% 機率額外看穿職階或星數。", "active_name": "超規外魔術駭入", "active_desc": "追加 +15 傷害並有 50% 使對手御主 CD+1。", "cd": 3},
    {"id": "elmelloi2", "name": "艾梅洛閣下II", "series": "事件簿", "img": "/static/masters/elmelloi2.png", "passive_name": "剝離與解構", "passive_desc": "情報無視隱蔽與濃霧；真名看破 +10 傷，失敗只扣 10 HP。", "active_name": "真名解析", "active_desc": "解析 1 位隨機存活對手並回復 +15 MP。", "cd": 4},
    {"id": "gil_master", "name": "吉爾伽美什〔賢王〕", "series": "Fate/Grand Order", "img": "/static/masters/gil_master.png", "passive_name": "烏魯克的財庫", "passive_desc": "最大魔力上限額外 +25 MP；且對局結算時額外獲得 +15 魔力稜鏡。", "active_name": "全知全能之星", "active_desc": "立即回復 +8 MP；本回合強制猜拳克制成功（x1.5，斷片制服為 x1.7），並追加 +15 固定傷害。", "cd": 4},
    # V3.0 新加入 8 位御主
    {"id": "aoko", "name": "蒼崎青子", "series": "魔法使之夜", "img": "/static/masters/aoko.png", "passive_name": "第五魔法的殘響", "passive_desc": "每次解放寶具後，下次普通攻擊傷害 +15%。", "active_name": "魔彈・破壞", "active_desc": "無視防禦／加固陣地，額外造成 +25 固定傷害。", "cd": 3},
    {"id": "alice", "name": "久遠寺有珠", "series": "魔法使之夜", "img": "/static/masters/alice.png", "passive_name": "童話魔術・使役", "passive_desc": "處於「已加固陣地」時，每回合白晝額外回 +6 HP / +6 MP。", "active_name": "橋之巨人", "active_desc": "強制鎖定對手逃跑，並追加 +18 固定傷害。", "cd": 4},
    {"id": "soujuurou", "name": "靜希草十郎", "series": "魔法使之夜", "img": "/static/masters/soujuurou.png", "passive_name": "山野的直覺", "passive_desc": "免疫濃霧與情報抹消干擾，且整場遭遇戰首次普通攻擊傷害 +20%。", "active_name": "無名的一擊", "active_desc": "無視一切減傷與加固陣地，造成 25 點真實傷害。", "cd": 4},
    {"id": "touko", "name": "蒼崎橙子", "series": "魔法使之夜", "img": "/static/masters/touko.png", "passive_name": "替身人偶", "passive_desc": "每場對局限 1 次，受到致命傷時以 20 HP 存活。", "active_name": "盧恩魔術・炎燒", "active_desc": "對「已加固陣地」或「Caster」額外造成 +30 固定傷害並震碎陣地。", "cd": 3},
    {"id": "waver", "name": "韋伯・維爾維特", "series": "Fate/Zero", "img": "/static/masters/waver.png", "passive_name": "努力家的解析", "passive_desc": "情報時額外回 +5 MP；每存活 3 回合，遭遇戰傷害 +5%（上限 +15%）。", "active_name": "弱點分析", "active_desc": "鎖定對手破綻，本回合遭遇戰傷害 +15% 並追加 +10 固定傷害。", "cd": 3},
    {"id": "irisviel", "name": "愛麗絲菲爾", "series": "Fate/Zero", "img": "/static/masters/irisviel.png", "passive_name": "天之衣", "passive_desc": "每回合白晝 +5 HP；致命傷且 MP≥25 時自動耗 25 MP 鎖血 10 HP（限 1 次）。", "active_name": "阿瓦隆共鳴", "active_desc": "耗 15 MP，回復 +22 HP，本回合受擊減傷 20%。", "cd": 4},
    {"id": "kuzuki", "name": "葛木宗一郎", "series": "Fate/stay night", "img": "/static/masters/kuzuki.png", "passive_name": "蛇之拳", "passive_desc": "持有獨立副血條葛木 HP 100/100（後排白晝 +5 HP）；上場時無法解放從者寶具，改用【無拍子・蛇之擊】。", "active_name": "戰線交替", "active_desc": "自由切換葛木／從者上場（CD 1）；葛木 HP 歸零則強制退回後排並進入 CD 6。", "cd": 1},
    {"id": "ayaka_sf", "name": "沙條綾香", "series": "Fate/strange Fake", "img": "/static/masters/ayaka_sf.png", "passive_name": "局外人的直覺", "passive_desc": "每場限 1 次免死鎖血 1 HP；自身 HP 低於 50% 時，白晝額外回 +6 MP。", "active_name": "圓桌的呼應", "active_desc": "立即回復 +10 HP / +8 MP，本回合減傷 25%；若受擊則下回合普攻 +12%。", "cd": 4},
]

EXCLUDED_FROM_SERVANT_POOL = {"蒼崎青子", "久遠寺有珠", "靜希草十郎", "蒼崎橙子"}

BOND_PAIRS = [
    ("tokiomi", "吉爾伽美什", "👑【臣屬與王】「時臣，你的忠誠吾收下了。」", 0, 15),
    ("shirou", "阿爾托莉雅", "⚔️【劍與鞘】「試問，你就是我的御主嗎？」", 15, 0),
    ("kariya", "蘭斯洛特", "🖤【狂亂的契約】「即使賭上性命，也要帶你贏下這場戰爭！」", 0, 20),
    ("kirei", "吉爾伽美什", "🍷【愉悅的共犯】「來吧，去尋找能讓你發笑的戲碼吧。」", 10, 10),
    ("bazett", "庫・丘林", "⚡【凱爾特的緣分】「好久不見了，光之子。」", 15, 0),
    ("rin", "衛宮", "💎【宿命的紅寶石】「別拖後腿喔，Archer！」", 0, 15),
    ("kiritsugu", "阿爾托莉雅", "🔫【正義的背道】「……為了拯救多數人，必須有所犧牲。」", 0, 15),
    ("kiritsugu", "衛宮", "🔫【殘影的繼承者】「你的理想，終究還是太天真。」", 10, 10),
    ("illya", "赫拉克勒斯", "❄️【無敵的守護神】「上吧，Berserker！把他們通通碾碎！」", 20, 0),
    ("kayneth", "迪爾姆德", "💧【騎士的忠誠】「主君啊，我將以這雙魔槍捍衛您的榮耀。」", 15, 0),
    ("sakura", "美杜莎", "💜【紫花的契約】「……我會守護櫻的，無論代價為何。」", 15, 10),
    ("sakura", "間桐", "🖤【黑聖杯的共鳴】「不要過來……我不想再傷害任何人了。」", 0, 20),
    ("sisigou", "莫德雷德", "💀【叛逆的共犯】「喂，大叔！這場戰爭我們贏定了！」", 15, 10),
    ("darnic", "弗拉德", "🦇【黑之陣營的執念】「千界樹的榮光，就由吾等之血來鑄就！」", 20, 0),
    ("amakusa", "塞米拉米斯", "🕊️【虛榮的空中庭園】「為了你的願望，妾身便暫且借你力量吧。」", 0, 20),
    ("ritsuka", "瑪修", "🛡️【迦勒底的羈絆】「前輩，這次也請多多指教！」", 15, 10),
    ("ritsuka", "梅林", "🌸【阿瓦隆的惡作劇】「哎呀，御主，需要幫忙的話隨時叫我喔！」", 0, 20),
    ("wodime", "凱尼斯", "🌠【天體與海神】「喂，基什塔利亞！別給本大爺下奇怪的命令！」", 15, 15),
    ("hakuno", "尼祿", "🌹【月之聖杯的奏者】「唔姆！奏者，見證余的黃金劇場吧！」", 10, 15),
    ("hakuno", "玉藻前", "🦊【良妻的誓言】「為了御主大人，玉藻會拼命加油的喔♪」", 10, 15),
    ("flat", "開膛手傑克", "🃏【規則外的拍檔】「欸嘿嘿，這次要一起把誰切開呢？」", 10, 15),
    ("flat", "諸葛孔明", "🃏【胃痛的老師】「弗拉特！你又把教室的術式改掉了對吧！」", 0, 20),
    ("elmelloi2", "伊斯坎達爾", "🍷【臣下與征服王】「哦，這不是小鬼頭嗎！變成熟了嘛！」", 15, 15),
    ("elmelloi2", "格蕾", "📖【倫敦的師徒】「師父……那個，請不要熬夜太晚了。」", 10, 15),
    ("waver", "伊斯坎達爾", "🍷【少年與征服王】「喂，笨蛋！別把我一個人丟下啊！」", 15, 15),
    ("gil_master", "恩奇都", "👑【吾友啊】「這次換你聽本王的號令了。」", 20, 20),
    ("gil_master", "吉爾伽美什", "👑【王的鏡像】「雜修？不，是過去那個不成熟的本王啊。」", 0, 15),
    ("irisviel", "阿爾托莉雅", "🕊️【銀線與聖劍】「阿爾托莉雅，請讓我成為你身後的盾與光。」", 15, 15),
    ("irisviel", "衛宮",       "🕊️【冬之記憶】「這份溫柔的背影……總覺得在哪裡見過。」", 10, 15),
    ("aoko",     "蒼崎",       "✨【雙重星火】「別誤會，我只是剛好順路來幫個忙。」", 10, 15),
    ("alice",    "知更鳥",     "🌙【童話的迴響】「夜晚的茶會，就交給我們吧。」", 15, 10),
    ("soujuurou","兩儀式",     "👁️【異質的共鳴】「你跟我一樣，都看得見不尋常的東西啊。」", 15, 10),
    ("touko",    "兩儀式",     "🚬【工房的契約】「別隨便把我的義手和人偶弄壞了，式。」", 10, 15),
    ("kuzuki",   "美狄亞",     "🥞【純白與沉默】「那個……您願意跟我一起喝杯茶嗎？雖然您都不怎麼說話呢。」", 15, 15),
    ("ayaka_sf", "理查一世",   "🦁【獅心與少女的誓約】「別露出那種表情嘛，御主！我們可是要一起唱著歌走下去的啊！」", 15, 15),
]

STANDARD_CLASSES = {
    "saber": "Saber", "archer": "Archer", "lancer": "Lancer",
    "rider": "Rider", "caster": "Caster", "assassin": "Assassin",
    "berserker": "Berserker", "ruler": "Ruler", "avenger": "Avenger",
}
CLASS_PASSIVES = {
    "Saber": "對魔力（受到寶具傷害 -20%）",
    "Archer": "單獨行動（休整 +5HP、攻擊 +10%）",
    "Lancer": "戰鬥續行（每場 1 次 HP 歸零以 15HP 存活）",
    "Rider": "騎乘（逃跑成功率 +15%）",
    "Caster": "陣地作成（加固減傷 65%、加固 +5MP、破陣反震 10 傷）",
    "Assassin": "氣息遮斷（突襲傷害 +20%，35% 避開偵察）",
    "Berserker": "狂化（基礎 HP+15、全傷 +20%、首擊減傷 10%、逃跑 -10%）",
    "Ruler": "神明裁決（受到一般與寶具傷害 -15%，撤退率穩定）",
    "Avenger": "復仇者（受擊回復 +6 MP；HP 低於 60% 傷害 +15%，低於 30% 傷害 +25%）",
}
CLASS_ESCAPE_BASE = {
    "Assassin": 0.45, "Rider": 0.40, "Archer": 0.35, "Caster": 0.32,
    "Lancer": 0.30, "Saber": 0.28, "Ruler": 0.30, "Avenger": 0.25, "Berserker": 0.20,
}

LOCATIONS = ["冬木教會", "柳洞寺", "遠坂邸", "深山町", "冬木大橋", "新都商業街", "冬木港"]
TEAM_LOCATIONS = ["圖利法斯教會", "米雷尼亞城塞", "空中庭園", "圖利法斯城鎮", "城郊森林", "大聖杯祭壇", "邊境荒野"]

LOC_EFFECTS = {
    "冬木教會":     {"name": "聖堂庇護", "desc": "安全區，可與神父言談回復；連待 3 天受肅清（45～55 傷）。"},
    "圖利法斯教會": {"name": "聖堂庇護", "desc": "安全區，可與神父言談回復；連待 3 天受肅清（45～55 傷）。"},
    "柳洞寺":       {"name": "靈脈充盈", "desc": "夜晚結束額外 +10 MP。"},
    "米雷尼亞城塞": {"name": "靈脈充盈", "desc": "夜晚結束額外 +10 MP。"},
    "遠坂邸":       {"name": "魔術工房", "desc": "休整額外 +8 MP；偵察可看穿目標是否加固。"},
    "空中庭園":     {"name": "魔術工房", "desc": "休整額外 +8 MP；偵察可看穿目標是否加固。"},
    "深山町":       {"name": "巷弄掩護", "desc": "遭遇戰撤退率 +10%。"},
    "圖利法斯城鎮": {"name": "巷弄掩護", "desc": "遭遇戰撤退率 +10%。"},
    "冬木大橋":     {"name": "決戰場域", "desc": "遭遇戰傷害 +10%、撤退率 -5%。"},
    "城郊森林":     {"name": "決戰場域", "desc": "遭遇戰傷害 +10%、撤退率 -5%。"},
    "新都商業街":   {"name": "補給交匯", "desc": "夜晚結束額外 +5 HP / +5 MP。"},
    "大聖杯祭壇":   {"name": "補給交匯", "desc": "夜晚結束額外 +5 HP / +5 MP。"},
    "冬木港":       {"name": "暗影交錯", "desc": "遭遇戰「突襲」傷害 +15%；破壞陣地額外 +5 固傷。"},
    "邊境荒野":     {"name": "暗影交錯", "desc": "遭遇戰「突襲」傷害 +15%；破壞陣地額外 +5 固傷。"},
}

RPS_BEATS = {"strike": "counter", "counter": "ambush", "ambush": "strike"}
MOVE_LABELS = {"strike": "🔴 強攻", "counter": "🛡️ 反擊", "ambush": "⚡ 突襲", "np": "💥 解放寶具", "flee": "🏃 逃跑"}

def get_room_locs(r: dict) -> tuple[list[str], str]:
    if r.get("mode") == "team7v7": return TEAM_LOCATIONS, "圖利法斯教會"
    return LOCATIONS, "冬木教會"

NP_TYPE_OVERRIDES = {
    "永久遙遠的理想鄉": ("support", "對人寶具"), "吾主在此": ("support", "對軍寶具"),
    "阿瓦隆": ("support", "結界寶具"), "遠離塵世的理想鄉": ("support", "結界寶具"),
    "王財": ("attack", "對人寶具"), "天地乖離開闢之星": ("attack", "對界寶具"),
    "誓約勝利之劍": ("attack", "對城寶具"),
    "石兵八陣": ("debuff", "對軍寶具"),
    "天之鎖": ("debuff", "對人寶具"),
    "無垢識・空之境界": ("debuff", "對人寶具"),
}

def _classify_np_target(raw_type: str) -> str:
    rt = str(raw_type or "").strip()
    if "對界" in rt or "Anti-World" in rt: return "對界寶具"
    if "對國" in rt or "Anti-Country" in rt: return "對國寶具"
    if "對城" in rt or "Anti-Fortress" in rt: return "對城寶具"
    if "對軍" in rt or "Anti-Army" in rt: return "對軍寶具"
    return "對人寶具"

FALLBACK_POOL = [
    {"id": None, "class": "Saber", "rarity": 5, "name": "阿爾托莉雅・潘德拉剛", "np": "誓約勝利之劍", "atk_max": 11221, "np_type": "attack", "np_target_type": "對城寶具", "str_rank": "B", "end_rank": "B", "agi_rank": "B", "mana_rank": "A", "luck": "A+", "np_rank": "A++", "skill_names": ["領袖氣質", "魔力放出", "直感"], "has_instinct": True, "has_divinity": False, "has_dragon": True, "has_high_mr": True, "face_url": "", "art_url": ""},
    {"id": None, "class": "Archer", "rarity": 5, "name": "吉爾伽美什", "np": "天地乖離開闢之星", "atk_max": 12280, "np_type": "attack", "np_target_type": "對界寶具", "str_rank": "B", "end_rank": "B", "agi_rank": "B", "mana_rank": "A", "luck": "A", "np_rank": "EX", "skill_names": ["領袖氣質", "黃金律", "收藏家"], "has_clairvoyance": True, "has_golden_rule": True, "has_divinity": True, "face_url": "", "art_url": ""},
    {"id": None, "class": "Archer", "rarity": 4, "name": "衛宮", "np": "無限劍製", "atk_max": 9398, "np_type": "attack", "np_target_type": "對軍寶具", "str_rank": "D", "end_rank": "C", "agi_rank": "C", "mana_rank": "B", "luck": "E", "np_rank": "E~A++", "skill_names": ["心眼（真）", "千里眼", "投影魔術"], "has_clairvoyance": True, "has_mind_eye": True, "has_divinity": False, "face_url": "", "art_url": ""},
    {"id": None, "class": "Lancer", "rarity": 5, "name": "斯卡哈", "np": "貫穿死翔之槍", "atk_max": 11375, "np_type": "attack", "np_target_type": "對人寶具", "str_rank": "B", "end_rank": "A", "agi_rank": "A", "mana_rank": "C", "luck": "D", "np_rank": "A+", "skill_names": ["魔境的智慧", "原初的盧恩", "殺神"], "has_swift": True, "has_high_mr": True, "has_divinity": False, "face_url": "", "art_url": ""},
    {"id": None, "class": "Rider", "rarity": 5, "name": "伊斯坎達爾", "np": "王之軍勢", "atk_max": 11560, "np_type": "attack", "np_target_type": "對軍寶具", "str_rank": "B", "end_rank": "A", "agi_rank": "D", "mana_rank": "C", "luck": "A+", "np_rank": "EX", "skill_names": ["領袖氣質", "軍略", "雷霆的征服者"], "has_divinity": True, "has_tactics": True, "face_url": "", "art_url": ""},
    {"id": None, "class": "Caster", "rarity": 5, "name": "梅林", "np": "永久遙遠的理想鄉", "atk_max": 10546, "np_type": "support", "np_target_type": "對人寶具", "str_rank": "B", "end_rank": "E", "agi_rank": "D", "mana_rank": "A", "luck": "C", "np_rank": "C", "skill_names": ["夢幻的領導力", "幻術", "英雄作成"], "has_clairvoyance": True, "has_territory": True, "has_fragile": True, "face_url": "", "art_url": ""},
    {"id": None, "class": "Assassin", "rarity": 5, "name": "山之翁", "np": "死告天使", "atk_max": 11848, "np_type": "attack", "np_target_type": "對人寶具", "str_rank": "B", "end_rank": "A", "agi_rank": "B", "mana_rank": "E", "luck": "E", "np_rank": "A", "skill_names": ["戰鬥續行", "信仰的加護", "晚鐘"], "has_faith_prot": True, "has_iron_will": True, "face_url": "", "art_url": ""},
    {"id": None, "class": "Berserker", "rarity": 4, "name": "赫拉克勒斯", "np": "射殺百頭", "atk_max": 10655, "np_type": "attack", "np_target_type": "對人寶具", "str_rank": "A+", "end_rank": "A", "agi_rank": "A", "mana_rank": "A", "luck": "B", "np_rank": "A", "skill_names": ["勇猛", "心眼（偽）", "戰鬥續行"], "has_bravery": True, "has_mind_eye": True, "has_divinity": True, "has_swift": True, "has_iron_will": True, "has_madness_loss": True, "face_url": "", "art_url": ""},
    {"id": None, "class": "Ruler", "rarity": 5, "name": "貞德", "np": "吾主在此", "atk_max": 9593, "np_type": "support", "np_target_type": "對軍寶具", "str_rank": "B", "end_rank": "B", "agi_rank": "A", "mana_rank": "A", "luck": "C", "np_rank": "A", "skill_names": ["啟示", "真名看破", "神明裁決"], "has_high_mr": True, "has_swift": True, "face_url": "", "art_url": ""},
    {"id": None, "class": "Avenger", "rarity": 5, "name": "貞德〔Alter〕", "np": "咆哮吧，吾之憤怒", "atk_max": 13244, "np_type": "attack", "np_target_type": "對軍寶具", "str_rank": "A", "end_rank": "C", "agi_rank": "A", "mana_rank": "A+", "luck": "E", "np_rank": "A+", "skill_names": ["自我改造", "龍之魔女", "泡沫之夢"], "has_swift": True, "has_dragon": True, "face_url": "", "art_url": ""},
]

FGO_POOL = []
DETAIL_CACHE: dict[int, dict] = {}
POOL_LOCK = threading.Lock()

def load_fgo_pool():
    global FGO_POOL
    with POOL_LOCK:
        if FGO_POOL: return FGO_POOL
        try:
            req = urllib.request.Request("https://api.atlasacademy.io/export/TW/basic_servant.json", headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp: raw = json.loads(resp.read().decode("utf-8"))
            pool, seen = [], set()
            for item in raw:
                if item.get("type") != "normal" or item.get("rarity", 0) not in (4, 5): continue
                cls_key = str(item.get("className", "")).lower()
                if cls_key not in STANDARD_CLASSES: continue
                name = (item.get("name") or "").strip()
                if not name or name in seen or name in EXCLUDED_FROM_SERVANT_POOL: continue
                seen.add(name)
                pool.append({"id": item.get("id"), "class": STANDARD_CLASSES[cls_key], "rarity": item.get("rarity"), "name": name, "np": "固有寶具", "atk_max": 10000, "np_type": "attack", "np_target_type": "對人寶具", "str_rank": "C", "end_rank": "C", "agi_rank": "C", "mana_rank": "C", "luck": "C", "np_rank": "C", "skill_names": [], "face_url": "", "art_url": "", "has_territory": (STANDARD_CLASSES[cls_key] == "Caster")})
            if len(pool) >= 20:
                FGO_POOL = pool; return FGO_POOL
        except Exception as e:
            print(f"[FGO API] 載入失敗：{e}", flush=True)
        FGO_POOL = FALLBACK_POOL.copy()
        return FGO_POOL

def _clean_stat(val, default="C") -> str:
    if not val: return default
    if isinstance(val, dict): val = val.get("original") or val.get("name") or next(iter(val.values()), default)
    return str(val).strip().upper() or default

def _rank_key(rank: str) -> str:
    r = str(rank or "C").strip().upper()
    if "EX" in r: return "EX"
    for k in ("A", "B", "C", "D", "E"):
        if r.startswith(k): return k
    return "C"

def _clean_np_name(val) -> str:
    s = str(val or "").replace("\n", " ").replace("\r", " ").strip()
    if not s or set(s) <= {"?", "？", "・", " "}:
        return ""
    return s

def fetch_servant_detail(servant_id: int, servant_class: str) -> dict:
    if servant_id in DETAIL_CACHE: return DETAIL_CACHE[servant_id].copy()
    result = {
        "np": f"{servant_class} 固有寶具", "atk_max": 10000, "np_type": "attack", "np_target_type": "對人寶具",
        "str_rank": "C", "end_rank": "C", "agi_rank": "C", "mana_rank": "C", "luck": "C", "np_rank": "C",
        "skill_names": [], "face_url": "", "art_url": "",
        "has_clairvoyance": False, "has_territory": (servant_class == "Caster"),
        "has_imperial_privilege": False, "has_mind_eye": False, "has_instinct": False,
        "has_bravery": False, "has_natural_body": False, "has_golden_rule": False,
        "has_high_speed_incantation": False, "has_pioneer": False,
        "has_innocent_monster": False, "has_info_erasure": False, "has_divinity": False,
        "has_swift": False, "has_faith_prot": False, "has_dragon": False,
        "has_high_mr": False, "has_tactics": False, "has_iron_will": False,
        "has_madness_loss": False, "has_fragile": False,
        "has_oblivion": False, "has_self_replenish": False, "has_outer_realm": False,
        "has_beast_auth": False, "has_sabotage": False,
    }
    try:
        req = urllib.request.Request(f"https://api.atlasacademy.io/nice/TW/servant/{servant_id}?lore=true", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp: detail = json.loads(resp.read().decode("utf-8"))
        if detail.get("atkMax"): result["atk_max"] = int(detail["atkMax"])
        extra = detail.get("extraAssets") or {}
        faces = (extra.get("faces") or {}).get("ascension") or {}
        graphs = (extra.get("charaGraph") or {}).get("ascension") or {}
        result["face_url"] = faces.get("1") or faces.get("2") or next(iter(faces.values()), "")
        result["art_url"] = graphs.get("2") or graphs.get("1") or next(iter(graphs.values()), "")
        profile = detail.get("profile") or {}
        stats = detail.get("stats") or profile.get("stats") or {}
        nps = detail.get("noblePhantasms") or []
        if not stats or not nps:
            try:
                na_req = urllib.request.Request(f"https://api.atlasacademy.io/nice/NA/servant/{servant_id}?lore=true", headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(na_req, timeout=8) as na_resp: na_detail = json.loads(na_resp.read().decode("utf-8"))
                if not stats: stats = na_detail.get("stats") or (na_detail.get("profile") or {}).get("stats") or {}
                if not nps: nps = na_detail.get("noblePhantasms") or []
            except Exception: pass
        if stats:
            sl = {str(k).lower(): v for k, v in stats.items()}
            result["str_rank"], result["end_rank"] = _clean_stat(sl.get("strength")), _clean_stat(sl.get("endurance"))
            result["agi_rank"], result["mana_rank"] = _clean_stat(sl.get("agility")), _clean_stat(sl.get("magic") or sl.get("mana"))
            result["luck"], result["np_rank"] = _clean_stat(sl.get("luck")), _clean_stat(sl.get("np") or sl.get("noblephantasm"))
        raw_skills, raw_passives = detail.get("skills") or [], detail.get("classPassive") or []
        skill_title_list = [(sk.get("name") or "").strip() for sk in raw_skills if (sk.get("name") or "").strip()]
        passive_title_list = [(ps.get("name") or "").strip() for ps in raw_passives if (ps.get("name") or "").strip()]
        all_skill_names = " | ".join(skill_title_list + passive_title_list)
        result["skill_names"] = list(dict.fromkeys(skill_title_list))[:3]
        for kw, field in [
            ("千里眼", "has_clairvoyance"), ("妖精眼", "has_clairvoyance"),
            ("陣地作成", "has_territory"),
            ("皇帝特權", "has_imperial_privilege"), ("心眼", "has_mind_eye"),
            ("直感", "has_instinct"), ("勇猛", "has_bravery"),
            ("天性的肉體", "has_natural_body"), ("黃金律", "has_golden_rule"),
            ("星之開拓者", "has_pioneer"), ("無辜的怪物", "has_innocent_monster"),
            ("情報抹消", "has_info_erasure"), ("神性", "has_divinity"),
            ("信仰的加護", "has_faith_prot"), ("軍略", "has_tactics"),
            ("忘卻補正", "has_oblivion"), ("自我回復", "has_self_replenish"),
            ("領域外生命", "has_outer_realm"), ("獸之權能", "has_beast_auth"),
            ("破壞工作", "has_sabotage"),
        ]:
            if kw in all_skill_names: result[field] = True
        if "高速神言" in all_skill_names or "高速詠唱" in all_skill_names: result["has_high_speed_incantation"] = True
        if any(kw in all_skill_names for kw in ("戰鬥續行", "不屈", "鋼鐵")): result["has_iron_will"] = True
        for p_name in passive_title_list:
            if "對魔力" in p_name:
                tail = p_name.replace("對魔力", "").strip().upper()
                if any(r in tail for r in ("EX", "A")): result["has_high_mr"] = True; break
        traits = [str(tr.get("name", "")).lower() for tr in (detail.get("traits") or [])]
        if any("dragon" == t or "dragon" in t for t in traits) or "龍種" in all_skill_names: result["has_dragon"] = True
        if _rank_key(result["agi_rank"]) in ("A", "EX") or any(k in all_skill_names for k in ("縮地", "神速")): result["has_swift"] = True
        if servant_class == "Berserker" and any("狂化" in p for p in passive_title_list): result["has_madness_loss"] = True
        if _rank_key(result["end_rank"]) in ("D", "E"): result["has_fragile"] = True
        np_n = ""
        if nps:
            np0 = nps[0]
            np_n = _clean_np_name(np0.get("name")) or _clean_np_name(np0.get("originalName"))
            rt = str(np0.get("type", "")).strip(); result["np_target_type"] = _classify_np_target(rt)
            override = next((v for k, v in NP_TYPE_OVERRIDES.items() if k in np_n), None)
            if override: result["np_type"], result["np_target_type"] = override
            else:
                funcs = np0.get("functions") or []
                if any("damage" in str(f.get("funcType", "")).lower() for f in funcs): result["np_type"] = "attack"
                else:
                    enemy_debuff = any(str(f.get("funcTargetType", "")).lower() in ("enemy", "enemyall", "enemyfull") for f in funcs)
                    result["np_type"] = "debuff" if enemy_debuff else "support"
        if not np_n:
            for region in ("NA", "JP"):
                try:
                    r_req = urllib.request.Request(f"https://api.atlasacademy.io/nice/{region}/servant/{servant_id}?lore=true", headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(r_req, timeout=8) as r_resp: r_detail = json.loads(r_resp.read().decode("utf-8"))
                    r_nps = r_detail.get("noblePhantasms") or []
                    if r_nps:
                        np_n = _clean_np_name(r_nps[0].get("name")) or _clean_np_name(r_nps[0].get("originalName"))
                        if np_n: break
                except Exception: pass
        if np_n:
            result["np"] = np_n
    except Exception as e:
        print(f"[FGO API] 詳情失敗 id={servant_id}: {e}", flush=True)
    DETAIL_CACHE[servant_id] = result.copy()
    return result

def ai_text(sys_prompt: str, prompt: str, fallback: str) -> str:
    if not ai_client: return fallback
    for model in MODEL_CANDIDATES:
        try:
            res = ai_client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(system_instruction=sys_prompt, temperature=0.85),
            )
            if res.text: return res.text.replace("**", "").strip()[:1500]
        except Exception as e:
            print(f"[Gemini API Error] model={model} {e}", flush=True)
    return fallback

def normalize_text(t: str) -> str:
    for ch in (" ", "・", "·", "-", "—", "（", "）", "(", ")", "《", "》", "「", "」"): t = t.replace(ch, "")
    return t.lower().strip()

STR_MULT_MAP = {"EX": 1.28, "A": 1.20, "B": 1.14, "C": 1.08, "D": 1.04, "E": 1.00}
END_HP_MAP   = {"EX": 50,   "A": 35,   "B": 24,   "C": 16,   "D": 8,    "E": 0}
END_DR_MAP   = {"EX": 8,    "A": 6,    "B": 4,    "C": 2,    "D": 1,    "E": 0}
AGI_ESC_MAP  = {"EX": 0.20, "A": 0.15, "B": 0.10, "C": 0.06, "D": 0.03, "E": 0.0}
MANA_MP_MAP  = {"EX": 55,   "A": 38,   "B": 26,   "C": 16,   "D": 8,    "E": 0}
NP_MULT_MAP  = {"EX": 1.42, "A": 1.30, "B": 1.20, "C": 1.12, "D": 1.06, "E": 1.00}

class PlayerState:
    def __init__(self, pid: str, name: str, sid: str | None, is_ai: bool, data: dict, master: dict, is_duel_mode: bool = False, team: str | None = None, title: str = "", bond_pts: int = 0):
        self.pid, self.name, self.sid, self.is_ai, self.team, self.title = pid, name, sid, is_ai, team, title
        self.servant_class, self.rarity, self.true_name = data["class"], data.get("rarity", 5), data["name"]
        self.np_name = _clean_np_name(data.get("np")) or f"{self.servant_class} 固有寶具"
        self.atk_max = int(data.get("atk_max", 10000))
        self.np_type, self.np_target_type = data.get("np_type", "attack"), data.get("np_target_type", "對人寶具")
        self.face_url, self.art_url = data.get("face_url", ""), data.get("art_url", "")
        self.str_rank, self.end_rank, self.agi_rank = str(data.get("str_rank", "C")).upper(), str(data.get("end_rank", "C")).upper(), str(data.get("agi_rank", "C")).upper()
        self.mana_rank, self.luck, self.np_rank = str(data.get("mana_rank", "C")).upper(), str(data.get("luck", "C")).upper(), str(data.get("np_rank", "C")).upper()
        self.skill_names = data.get("skill_names") or []
        self.passive_name = CLASS_PASSIVES.get(self.servant_class, "職階特性")

        # V3.0 跨局羈絆 & 3 AP 系統
        self.bond_pts = max(0, int(bond_pts or 0))
        self.bond_gain_this_game = 0
        self.bond_lv, _ = get_bond_level(self.bond_pts)
        self.ap = V3_MAX_AP
        self.ap_used_map: dict[str, int] = {}
        self.ap_buffs: set[str] = set()
        self.jammed_this_turn = False
        self.jam_immune_turns = 0
        self.cc_immune_turns = 0
        self.healing_halved = False
        self.aoko_after_np = False
        self.soujuurou_first_hit_used = False
        self.touko_doll_available = (master["id"] == "touko")
        self.touko_doll_triggered = False
        self.touko_repaired = False
        self.irisviel_guts_used = False
        self.next_np_dmg_mult = 1.0
        self.alive_rounds = 0

        # 葛木宗一郎專屬狀態
        self.kuzuki_max_hp = 100 if master["id"] == "kuzuki" else 0
        self.kuzuki_hp = self.kuzuki_max_hp
        self.kuzuki_on_field = False
        self.kuzuki_switched_this_turn = False
        self.kuzuki_hit_targets: set[str] = set()

        # 沙條綾香專屬狀態
        self.ayaka_guts_used = False
        self.ayaka_counter_buff = False

        self.special_saint_graph = None
        if random.random() < 0.05:
            self.special_saint_graph = random.choice(["grand", "alter"])

        self.dmg_dealt = 0
        self.reveals_done = 0

        self.has_clairvoyance, self.has_territory = bool(data.get("has_clairvoyance", False)), (self.servant_class == "Caster" or bool(data.get("has_territory", False)))
        self.has_imperial_privilege, self.has_mind_eye = bool(data.get("has_imperial_privilege", False)), bool(data.get("has_mind_eye", False))
        self.has_instinct, self.has_bravery = bool(data.get("has_instinct", False)), bool(data.get("has_bravery", False))
        self.has_natural_body, self.has_golden_rule = bool(data.get("has_natural_body", False)), bool(data.get("has_golden_rule", False))
        self.has_high_speed_incantation, self.has_pioneer = bool(data.get("has_high_speed_incantation", False)), bool(data.get("has_pioneer", False))
        self.has_innocent_monster, self.has_info_erasure = bool(data.get("has_innocent_monster", False)), bool(data.get("has_info_erasure", False))
        self.has_divinity = bool(data.get("has_divinity", False))
        self.has_swift = bool(data.get("has_swift", False))
        self.has_faith_prot = bool(data.get("has_faith_prot", False))
        self.has_dragon = bool(data.get("has_dragon", False))
        self.has_high_mr = bool(data.get("has_high_mr", False))
        self.has_tactics = bool(data.get("has_tactics", False))
        self.has_iron_will = bool(data.get("has_iron_will", False))
        self.has_madness_loss = bool(data.get("has_madness_loss", False))
        self.has_fragile = bool(data.get("has_fragile", False))
        self.has_oblivion = bool(data.get("has_oblivion", False))
        self.has_self_replenish = bool(data.get("has_self_replenish", False))
        self.has_outer_realm = bool(data.get("has_outer_realm", False))
        self.has_beast_auth = bool(data.get("has_beast_auth", False))
        self.has_sabotage = bool(data.get("has_sabotage", False))
        self.imperial_used = False

        arrogant_names = ["奧斯曼狄斯", "伊斯坎達爾", "摩根", "貞德〔Alter〕", "尼祿", "卡利古拉", "伊凡雷帝"]
        self.has_kings_contempt = ("吉爾伽美什" in self.true_name)
        self.has_arrogance = (not self.has_kings_contempt) and (bool(data.get("has_arrogance", False)) or any(k in self.true_name for k in arrogant_names))

        self.escape_locked = False
        self.bounty_prisms = 0
        self.support_sudden_used = 0
        self.berserker_first_hit_taken = False
        self.atlas_cleanse_available = False
        self.fifth_true_block_available = False
        self.frag_2004_guts_available = (self.special_saint_graph == "alter")
        self.madness_locked_this_turn = False
        self.pioneer_available = self.has_pioneer

        lk_key = _rank_key(self.luck)
        lt = {"EX": (0.10, 0.15, 0.10, -5), "A": (0.10, 0.15, 0.10, -5), "B": (0.05, 0.08, 0.05, 0), "C": (0.0, 0.0, 0.0, 0), "D": (-0.03, 0.0, 0.0, 3), "E": (-0.05, 0.0, 0.0, 6)}.get(lk_key, (0.0, 0.0, 0.0, 0))
        self.luck_esc, self.luck_crit, self.luck_evade, self.luck_debuff_mod = lt[0], lt[1] + (0.15 if self.has_instinct else 0.0), lt[2], lt[3]

        self.is_duel_mode = is_duel_mode
        if master["id"] == "sisigou":
            m_copy = master.copy()
            m_copy["passive_name"] = "死靈偵察（單挑模式）" if is_duel_mode else "死靈魔術師（多人模式）"
            m_copy["passive_desc"] = "進入白晝自動獲 1 條輕量情報，猜錯反噬降至 8 HP。" if is_duel_mode else "淘汰對手回復 +20 HP / +20 MP。"
            self.master = m_copy
        else:
            self.master = master
        self.master_cd, self.master_active, self.np_sealed_turns = 0, False, 0
        self.mystic_choices, self.mystic_code = random.sample(MYSTIC_CODE_POOL, 3), None

        self.str_mult = STR_MULT_MAP[_rank_key(self.str_rank)]
        self.end_hp_bonus = END_HP_MAP[_rank_key(self.end_rank)]
        self.end_dr = END_DR_MAP[_rank_key(self.end_rank)]
        self.agi_esc_bonus = AGI_ESC_MAP[_rank_key(self.agi_rank)]
        self.mana_mp_bonus = MANA_MP_MAP[_rank_key(self.mana_rank)]
        self.np_rank_mult = NP_MULT_MAP[_rank_key(self.np_rank)] * (1.10 if self.special_saint_graph == "grand" else 1.0)

        bm = max(0.85, min(1.35, round(self.atk_max / 10000.0, 2)))
        bm = round(bm * self.str_mult, 2)
        if self.servant_class == "Archer": bm = round(bm * 1.10, 2)
        elif self.servant_class == "Berserker": bm = round(bm * 1.20, 2)
        if self.has_innocent_monster: bm = round(bm + 0.08, 2)
        if self.has_dragon: bm = round(bm + 0.08, 2)
        if self.special_saint_graph == "alter": bm = round(bm * 1.10, 2)
        self.atk_mult = bm

        esc = CLASS_ESCAPE_BASE.get(self.servant_class, 0.30) + self.agi_esc_bonus + (0.15 if self.servant_class == "Rider" else (-0.10 if self.servant_class == "Berserker" else 0.0)) + (0.15 if self.has_swift else 0.0)
        self.escape_rate = min(0.80, max(0.10, esc))
        self.guts_available, self.next_dmg_halved = (self.servant_class == "Lancer"), False
        self.max_hp = 200 + self.end_hp_bonus + (15 if self.has_natural_body else 0) + (15 if self.has_dragon else 0) + (15 if self.servant_class == "Berserker" else 0)
        self.hp = self.max_hp
        # V3.0 平衡後 MP 上限：凜 +25、伊莉雅 +20、賢王 +25、羈絆 Lv.2 +10
        bond_mp = 10 if self.bond_lv >= 2 else 0
        self.max_mp = 100 + self.mana_mp_bonus + (25 if self.master["id"] == "rin" else 0) + (20 if self.master["id"] == "illya" else 0) + (25 if self.master["id"] == "gil_master" else 0) + (15 if self.special_saint_graph == "grand" else 0) + bond_mp
        self.mp = self.max_mp
        self.command_seals = 3
        self.alive, self.location, self.fortified, self.revealed = True, None, False, False
        self.np_buff, self.escaped, self.gathered_intel = False, False, False
        self.intel_history: dict[str, list[str]] = {}
        self.night_action, self.church_streak = None, 0

    def has_mc(self, mid: str) -> bool: return bool(self.mystic_code and self.mystic_code["id"] == mid)
    def has_bond_np(self) -> bool:
        """達成原作羈絆組合，或跨局羈絆 Lv.5（靈魂共鳴）時解鎖羈絆寶具"""
        return self.bond_lv >= 5 or _is_bond_pair(self.master["id"], self.true_name)

    def eff_escape_rate(self) -> float:
        bonus = (
            (0.15 if self.has_mc("tropical") else 0.0)
            + (0.15 if "evade" in self.ap_buffs else 0.0)
            + (0.15 if "soujuurou_evade" in self.ap_buffs else 0.0)
            + (0.10 if "ritsuka_cheer" in self.ap_buffs else 0.0)
            + (0.15 if "kuzuki_self_ap2" in self.ap_buffs else 0.0)
            + (0.10 if "kuzuki_ult_evade" in self.ap_buffs else 0.0)
            + (0.15 if "ayaka_evade" in self.ap_buffs else 0.0)
            - (0.10 if "bazett_rune" in self.ap_buffs else 0.0)
        )
        if self.location in ("深山町", "圖利法斯城鎮"):
            bonus += 0.10
        elif self.location in ("冬木大橋", "城郊森林"):
            bonus -= 0.05
        return min(V3_MAX_FLEE, max(0.05, self.escape_rate + self.luck_esc + bonus))

    def np_cost(self, weather: str = "clear") -> int:
        if self.master["id"] == "kuzuki" and self.kuzuki_on_field:
            return 40
        base = 45 if self.master["id"] == "kariya" else 60
        base -= (15 if self.has_high_speed_incantation else 0)
        base -= (5 if self.has_mc("frag_2004") else 0)
        base -= (5 if self.bond_lv >= 3 else 0)
        if self.has_bond_np(): base -= 10
        if self.has_imperial_privilege and not self.imperial_used: base -= 10
        if weather == "dry": base += 15
        return max(V3_MIN_NP_COST, base)

    def special_skills(self) -> list[str]:
        desc_map = [
            ("has_clairvoyance", "千里眼／妖精眼（無視猜拳不利、情報看穿 MP）"),
            ("has_territory", "陣地作成（加固減傷65%、加固+5MP、破陣反震10傷）"),
            ("has_imperial_privilege", "皇帝特權（第1次寶具消耗MP-10）"),
            ("has_mind_eye", "心眼（迴避與反制補正）"),
            ("has_instinct", "直感（暴擊率+15%）"),
            ("has_bravery", "勇猛（強攻傷害+10%）"),
            ("has_natural_body", "天性的肉體（HP上限+15、每回合回+5HP）"),
            ("has_golden_rule", "黃金律（休整+10MP、結算稜鏡+10）"),
            ("has_high_speed_incantation", "高速神言（寶具消耗MP-15）"),
            ("has_pioneer", "星之開拓者（每場1次HP歸零以15HP存活）"),
            ("has_innocent_monster", "無辜的怪物（傷害+8%、敵方猜錯反噬+5HP）"),
            ("has_info_erasure", "情報抹消（干擾敵方情報蒐集）"),
            ("has_divinity", "神性（受控場寶具封印2回合）"),
            ("has_swift", "神速（逃跑+15%、突襲獲勝傷害+10%）"),
            ("has_faith_prot", "信仰的加護（每回合回+6HP、受看破傷害-8）"),
            ("has_dragon", "龍種（傷害+8%、HP上限+15）"),
            ("has_high_mr", "對魔力・極（受寶具與御主魔術傷-10、25%免鎖逃）"),
            ("has_tactics", "軍略（多人/7v7傷害+15%、寶具鎖敵+10傷）"),
            ("has_iron_will", "鋼鐵意志（HP<40%減傷15%、休整回HP+10）"),
            ("has_madness_loss", "狂氣失控（debuff：每回合20%無法反擊與逃跑）"),
            ("has_fragile", "脆弱（debuff：耐久D/E，受強攻與攻擊寶具傷+8%）"),
            ("has_oblivion", "忘卻補正（受擊額外回+5MP）"),
            ("has_self_replenish", "自我回復・魔力（每回合白晝額外回+8MP）"),
            ("has_outer_realm", "領域外生命（免疫濃霧與黑泥負面減益）"),
            ("has_beast_auth", "獸之權能（攻擊固定+5傷）"),
            ("has_sabotage", "破壞工作（攻擊無視對手加固陣地）"),
        ]
        res = [lbl for attr, lbl in desc_map if getattr(self, attr)]
        if self.has_bond_np(): res.insert(0, "💞 羈絆寶具（寶具消耗MP-10、威力/控場+20%、輔助+12HP）")
        if self.special_saint_graph == "grand": res.insert(0, "👑 冠位靈基（寶具倍率+10%、MP上限+15）")
        elif self.special_saint_graph == "alter": res.insert(0, "🖤 黑化靈基（全傷害+10%、額外1次續行10HP）")
        if self.has_arrogance: res.append("傲慢（debuff：第10回合前傷害-5%）")
        if self.has_kings_contempt: res.append("王之蔑視（debuff：禁用寶具；教會決戰、存活≤2人或自身HP<35%時解封）")
        return res

    def to_public(self, viewer_pid: str | None = None, can_see_stats: bool = True, can_see_loc: bool = False) -> dict:
        show_stats = can_see_stats or (self.pid == viewer_pid) or not self.alive
        return {
            "pid": self.pid, "name": self.name, "title": self.title, "team": self.team, "is_ai": self.is_ai,
            "master_name": self.master["name"], "master_img": self.master.get("img", ""),
            "mc_name": self.mystic_code["name"] if self.mystic_code else None,
            "hp": self.hp if show_stats else None, "max_hp": self.max_hp if show_stats else None,
            "mp": self.mp if show_stats else None, "max_mp": self.max_mp if show_stats else None,
            "location": self.location if (can_see_loc or self.pid == viewer_pid) else None,
            "seals": self.command_seals, "alive": self.alive, "fortified": self.fortified,
            "revealed": self.revealed,
            "servant_class": self.servant_class if (self.revealed or not self.alive) else None,
            "rarity": self.rarity if (self.revealed or not self.alive) else None,
            "true_name": self.true_name if (self.revealed or not self.alive) else None,
            "face_url": self.face_url if (self.revealed or not self.alive) else "",
        }

    def to_private(self, weather: str = "clear") -> dict:
        d = self.to_public(viewer_pid=self.pid, can_see_stats=True, can_see_loc=True)
        d.update({
            "servant_class": self.servant_class, "rarity": self.rarity, "true_name": self.true_name,
            "np_name": self.np_name, "np_type": self.np_type, "np_target_type": self.np_target_type,
            "np_cost": self.np_cost(weather), "atk_max": self.atk_max, "atk_mult": self.atk_mult,
            "face_url": self.face_url, "art_url": self.art_url,
            "str_rank": self.str_rank, "end_rank": self.end_rank, "agi_rank": self.agi_rank,
            "mana_rank": self.mana_rank, "luck": self.luck, "np_rank": self.np_rank,
            "luck_crit": int(self.luck_crit * 100), "luck_esc": int(self.luck_esc * 100),
            "escape_rate": int(self.eff_escape_rate() * 100), "luck_debuff_mod": self.luck_debuff_mod,
            "passive_name": self.passive_name, "skill_names": self.skill_names,
            "special_skills": self.special_skills(), "master": self.master,
            "master_cd": self.master_cd, "master_active": self.master_active,
            "mystic_choices": self.mystic_choices, "mystic_code": self.mystic_code,
            "location": self.location, "gathered_intel": self.gathered_intel,
            "night_action": self.night_action, "np_sealed_turns": self.np_sealed_turns,
            "escape_locked": self.escape_locked, "madness_locked_this_turn": self.madness_locked_this_turn,
            "ap": self.ap, "ap_used_map": self.ap_used_map,
            "bond_pts": self.bond_pts, "bond_lv": self.bond_lv,
            "has_bond_np": self.has_bond_np(),
            "touko_doll_available": self.touko_doll_available,
            "touko_doll_triggered": self.touko_doll_triggered,
            "touko_repaired": self.touko_repaired,
            "kuzuki_hp": self.kuzuki_hp,
            "kuzuki_max_hp": self.kuzuki_max_hp,
            "kuzuki_on_field": self.kuzuki_on_field,
        })
        return d

ROOMS: dict[str, dict] = {}
SID_TO_ROOM: dict[str, tuple[str, str]] = {}

def _are_allied(r: dict, pid1: str, pid2: str) -> bool:
    return any(set(al["pids"]) == {pid1, pid2} and al["until_round"] >= r["round_num"] for al in r.get("alliances", []))

def _is_bond_pair(master_id: str, true_name: str) -> bool:
    return any(bm_id == master_id and bs_kw in true_name for bm_id, bs_kw, _, _, _ in BOND_PAIRS)

def gen_code() -> str:
    while True:
        c = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
        if c not in ROOMS: return c

def emit_lobby_list():
    socketio.emit("lobby_list", {"rooms": [{"code": c, "mode": r.get("mode", "ffa"), "max_players": r.get("max_players", 7), "host": r["host_name"], "count": len(r["members"]), "started": r["started"], "member_pids": [m["pid"] for m in r["members"]]} for c, r in ROOMS.items() if r["phase"] != "ended"]})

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
    locs, church_name = get_room_locs(r)
    avail_locs = [l for l in locs if l not in r["blocked_locations"]]
    church_safe = not (len(avail_locs) == 1 and avail_locs[0] == church_name)
    w_key = r.get("weather", "clear")
    w_info = WEATHER_POOL.get(w_key, WEATHER_POOL["clear"])
    state_common = {
        "code": code, "mode": r.get("mode", "ffa"), "max_players": r.get("max_players", 7),
        "church_name": church_name, "host_pid": r["host_pid"], "started": r["started"],
        "phase": r["phase"], "round_num": r["round_num"],
        "weather": w_key, "weather_name": w_info["name"], "weather_desc": w_info["desc"],
        "alliances": r.get("alliances", []),
        "members": [{"pid": m["pid"], "name": m["name"], "title": m.get("title", ""), "is_ai": m["is_ai"], "team": m.get("team")} for m in r["members"]],
        "avail_locs": avail_locs, "blocked_locs": sorted(r["blocked_locations"]),
        "loc_effects": LOC_EFFECTS,
        "church_safe": church_safe, "logs": r["logs"][-25:], "chats": r.get("chats", [])[-40:]
    }
    for m in r["members"]:
        if not m["sid"]: continue
        pid = m["pid"]
        viewer = r["states"].get(pid)
        players_pub = []
        for st in r["states"].values():
            is_ally = bool(viewer and ((viewer.team is not None and st.team == viewer.team) or _are_allied(r, pid, st.pid)))
            players_pub.append(st.to_public(viewer_pid=pid, can_see_stats=is_ally, can_see_loc=is_ally))
        me = viewer.to_private(w_key) if viewer else None
        duel_info = None
        for d in r["duels"]:
            if pid in d["pids"] and not d["resolved"] and viewer:
                opps = [{"pid": r["states"][oid].pid, "name": r["states"][oid].name, "hp": None, "mp": None} for oid in d["pids"] if oid != pid and r["states"][oid].alive and (viewer.team is None or r["states"][oid].team != viewer.team)]
                if opps:
                    tags = []
                    if viewer.fortified: tags.append("[已加固]")
                    if viewer.kuzuki_on_field: tags.append("[葛木迎戰中]")
                    if viewer.master_active: tags.append(f"[{viewer.master['active_name']}]")
                    for bid in viewer.ap_buffs: tags.append(f"[{bid}]")
                    duel_info = {"id": d["id"], "loc": d["loc"], "opp_name": "、".join(o["name"] for o in opps), "opponents": opps, "picked": pid in d["choices"], "sudden_death": bool(d.get("sudden_death", False)), "tags": " ".join(tags)}
        socketio.emit("room_state", {**state_common, "players": players_pub, "me": me, "duel": duel_info}, to=m["sid"])

def _kings_contempt_unlocked(r: dict, st: PlayerState) -> bool:
    locs, church_name = get_room_locs(r)
    avail = [l for l in locs if l not in r["blocked_locations"]]
    return (len(avail) == 1 and avail[0] == church_name) or sum(1 for s in r["states"].values() if s.alive) <= 2 or st.hp < st.max_hp * 0.35

def _build_battle_report(r: dict) -> dict:
    all_st = list(r["states"].values())
    mvp = max(all_st, key=lambda s: s.dmg_dealt) if all_st else None
    detective = max(all_st, key=lambda s: s.reveals_done) if all_st else None
    return {
        "rounds": r["round_num"],
        "mvp_name": mvp.name if mvp and mvp.dmg_dealt > 0 else "無",
        "mvp_dmg": mvp.dmg_dealt if mvp else 0,
        "det_name": detective.name if detective and detective.reveals_done > 0 else "無",
        "det_cnt": detective.reveals_done if detective else 0,
        "np_casts": r.get("np_casts", 0),
    }

def check_win(code: str) -> bool:
    r = ROOMS[code]; alive = [s for s in r["states"].values() if s.alive]
    if r.get("mode") == "team7v7":
        red_alive = [s for s in alive if s.team == "red"]
        blk_alive = [s for s in alive if s.team == "black"]
        if not red_alive or not blk_alive:
            r["phase"] = "ended"
            win_team = "red" if red_alive else ("black" if blk_alive else None)
            label = "紅方陣營" if win_team == "red" else ("黑方陣營" if win_team == "black" else "同歸於盡")
            rewards = {pid: {"rank": 1 if st.team == win_team else 2, "gain": (50 if st.team == win_team else 15) + (10 if st.has_golden_rule else 0) + (15 if st.master["id"] == "gil_master" else 0) + st.bounty_prisms, "name": st.name, "won": st.team == win_team, "reveals": st.reveals_done, "dmg": st.dmg_dealt, "bond_gain": st.bond_gain_this_game, "bond_pts": {st.true_name: st.bond_pts}} for pid, st in r["states"].items()}
            winner_text = f"🏆 聖杯大戰（7v7）落幕！最終勝者：【{label}】！" if win_team else "⚔️ 紅黑雙方同歸於盡，聖杯消散！"
            add_log(code, winner_text, "win"); room_broadcast(code, "game_over", {"rewards": rewards, "winner_text": winner_text, "report": _build_battle_report(r)}); sync_room(code); emit_lobby_list()
            return True
        return False
    if len(alive) <= 1:
        r["phase"] = "ended"
        ranked = [a.pid for a in alive] + list(reversed(r["elim_order"]))
        for pid in r["states"]:
            if pid not in ranked: ranked.append(pid)
        pt = {1: 50, 2: 30, 3: 20}
        rewards = {pid: {"rank": idx, "gain": pt.get(idx, 10) + (10 if r["states"][pid].has_golden_rule else 0) + (15 if r["states"][pid].master["id"] == "gil_master" else 0) + r["states"][pid].bounty_prisms, "name": r["states"][pid].name, "won": (idx == 1), "reveals": r["states"][pid].reveals_done, "dmg": r["states"][pid].dmg_dealt, "bond_gain": r["states"][pid].bond_gain_this_game, "bond_pts": {r["states"][pid].true_name: r["states"][pid].bond_pts}} for idx, pid in enumerate(ranked, start=1)}
        winner_text = f"🏆 聖杯戰爭落幕！最終勝者：{alive[0].name}（{alive[0].master['name']} × {alive[0].servant_class}・{alive[0].true_name}）" if alive else "⚔️ 最後的從者同歸於盡，聖杯消散！"
        add_log(code, winner_text, "win"); room_broadcast(code, "game_over", {"rewards": rewards, "winner_text": winner_text, "report": _build_battle_report(r)}); sync_room(code); emit_lobby_list()
        return True
    return False

def trigger_random_event(code: str):
    r = ROOMS.get(code)
    if not r: return
    alive = [s for s in r["states"].values() if s.alive]
    if len(alive) < 2: return
    r["bounty_pid"] = None; r["bounty_claimed_this_round"] = False; r["mana_surge"] = False
    if random.random() > 0.55 and not r.get("quiet_night", False): return
    event = random.choice(["mana_surge", "collapse", "bounty", "new_year_red_envelope"])
    locs, church_name = get_room_locs(r)
    if event == "mana_surge":
        r["mana_surge"] = True
        for st in alive: st.mp = min(st.max_mp, st.mp + 20)
        add_log(code, "⚡【突發事件｜聖杯的脈動】全場存活從者回復 +20 MP，本回合傷害 +20%！", "phase")
    elif event == "collapse":
        blockable = [l for l in locs if l != church_name and l not in r["blocked_locations"]]
        if len(blockable) >= 2:
            ban_loc = random.choice(blockable); r["blocked_locations"].add(ban_loc); affected = []
            for st in alive:
                if st.location == ban_loc: st.fortified = False; st.location = None; affected.append(st.name)
            add_log(code, f"🌋【突發事件｜地脈崩塌】【{ban_loc}】永久封鎖！" + (f" {', '.join(affected)} 陣地被震碎！" if affected else ""), "combat")
    elif event == "bounty":
        target = max(alive, key=lambda s: (s.command_seals, s.hp))
        r["bounty_pid"] = target.pid
        add_log(code, f"🎯【突發事件｜獵殺令】鎖定【{target.name}】！首擊者 +20 HP/+20 MP/+20 稜鏡，補刀 +10 稜鏡！", "death")
    elif event == "new_year_red_envelope":
        for st in alive:
            st.bounty_prisms += 15
        add_log(code, "🧧【新春事件｜壓歲稜鏡】全場存活御主本局結算額外 +15 稜鏡！", "win")

def advance_to_night(code: str):
    r = ROOMS[code]; r["phase"] = "night"
    locs, church_name = get_room_locs(r)
    avail = [l for l in locs if l not in r["blocked_locations"]] or [church_name]
    church_safe = not (len(avail) == 1 and avail[0] == church_name)
    has_human_pending = False
    for st in r["states"].values():
        if not st.alive: continue
        if not st.location or st.location in r["blocked_locations"]: st.location = random.choice(avail); st.fortified = False
        st.night_action = None
        if st.is_ai:
            if st.location == church_name and church_safe:
                st.night_action = "church_chat"
            elif st.hp < st.max_hp * 0.30 and random.random() < 0.65:
                st.night_action = "flee"
            elif st.hp < st.max_hp * 0.55 or st.mp < st.max_mp * 0.30:
                st.night_action = "rest"
            elif st.location in ("冬木港", "邊境荒野") and random.random() < 0.45:
                st.night_action = "sabotage"
            else:
                st.night_action = random.choice(["fight", "fight", "fortify", "sabotage"])
                if st.night_action == "fortify":
                    st.fortified = True
        else: has_human_pending = True
    room_broadcast(code, "sfx", {"kind": "night"})
    add_log(code, f"🌙 第 {r['round_num']} 夜降臨！請各位御主選擇今晚的夜晚行動。", "phase")
    sync_room(code)
    if not has_human_pending: maybe_resolve_night(code)

def maybe_resolve_night(code: str):
    r = ROOMS[code]
    if r["phase"] == "night" and all(s.night_action is not None for s in r["states"].values() if s.alive): resolve_night(code)

def resolve_night(code: str):
    r = ROOMS[code]; locs, church_name = get_room_locs(r)
    weather = r.get("weather", "clear")
    church_safe = not (len([l for l in locs if l not in r["blocked_locations"]]) == 1 and church_name not in r["blocked_locations"])
    loc_map: dict[str, list[PlayerState]] = {}
    for st in r["states"].values():
        if not st.alive: continue
        if st.location == church_name and church_safe:
            st.church_streak += 1
            if st.church_streak >= 3:
                dmg = max(1, random.randint(45, 55) + st.luck_debuff_mod)
                st.hp = max(0, st.hp - dmg); st.fortified = False; st.location = None; st.church_streak = 0
                add_log(code, f"⛪【監督者的肅清】{st.name} 連續 3 天窩在{church_name}！受到 {dmg} 點傷害！", "death")
                if st.hp <= 0: st.alive = False; r["elim_order"].append(st.pid); room_broadcast(code, "sfx", {"kind": "death"}); add_log(code, f"💀 {st.name} 退場！", "death")
            else:
                add_log(code, f"⛪ {st.name} 在{church_name}受到庇護（連續第 {st.church_streak} 天）。", "info")
            continue
        st.church_streak = 0
        if st.night_action == "fortify":
            st.fortified = True
            if st.has_territory: st.mp = min(st.max_mp, st.mp + 5)
            if st.master["id"] == "shirou":
                st.hp = min(st.max_hp, st.hp + 5 + (8 if "shirou_proj" in st.ap_buffs else 0))
        elif st.night_action == "dismantle": st.fortified = False
        loc_map.setdefault(st.location, []).append(st)

    for loc, fs in loc_map.items():
        for sab in [p for p in fs if p.night_action == "sabotage"]:
            if sab.master["id"] == "shirou":
                sab.hp = min(sab.max_hp, sab.hp + 5 + (8 if "shirou_proj" in sab.ap_buffs else 0))
            targets = [p for p in fs if p.pid != sab.pid and p.fortified and (sab.team is None or p.team != sab.team) and not _are_allied(r, sab.pid, p.pid)]
            for tgt in targets:
                sab_dmg = 15 + (5 if loc in ("冬木港", "邊境荒野") else 0)
                tgt.fortified = False; tgt.hp = max(0, tgt.hp - sab_dmg); sab.dmg_dealt += sab_dmg
                add_log(code, f"🔨 {sab.name} 震碎 {tgt.name} 的防禦造成 {sab_dmg} 傷！", "combat")
                if tgt.has_territory:
                    sab.hp = max(0, sab.hp - 10); tgt.dmg_dealt += 10
                    add_log(code, f"✨ {tgt.name} 的【陣地作成】反震 {sab.name} 10 點固定傷害！", "combat")
                for victim in (tgt, sab):
                    if victim.hp <= 0 and victim.alive:
                        victim.alive = False; r["elim_order"].append(victim.pid); room_broadcast(code, "sfx", {"kind": "death"})
                        add_log(code, f"💀 {victim.name} 退場！", "death")

    if check_win(code): return
    duels = []
    for loc, fs in loc_map.items():
        fs = [p for p in fs if p.alive]
        if not fs: continue
        encountered = any((fs[i].team is None or fs[i].team != fs[j].team) and not _are_allied(r, fs[i].pid, fs[j].pid) for i in range(len(fs)) for j in range(i + 1, len(fs)))
        for s in fs:
            if s.night_action == "rest":
                base_hg = 15 + (5 if s.servant_class == "Archer" else 0) + (5 if s.master["id"] == "ritsuka" else 0) + (10 if s.master["id"] == "darnic" and s.hp < s.max_hp * 0.5 else 0) + (10 if s.has_iron_will else 0) + (5 if weather == "snow" else 0)
                base_mg = 20 + (10 if s.master["id"] == "ritsuka" else 0) + (10 if s.has_golden_rule else 0) + (12 if s.master["id"] == "illya" else 0) + (10 if s.has_mc("mage_assoc") else 0) + (8 if s.location in ("遠坂邸", "空中庭園") else 0)
                if weather == "mud" and not s.has_outer_realm: base_hg //= 2; base_mg //= 2
                if s.healing_halved: base_hg //= 2; base_mg //= 2
                hg, mg = (base_hg // 2, base_mg // 2) if encountered else (base_hg, base_mg)
                s.hp = min(s.max_hp, s.hp + hg); s.mp = min(s.max_mp, s.mp + mg)
                add_log(code, f"😴 {s.name} 在 {loc} 休整（+{hg} HP / +{mg} MP）。", "combat" if encountered else "info")
        if not encountered: continue
        active_fs = []
        for s in fs:
            if s.escaped and not s.escape_locked:
                add_log(code, f"💨 {loc}：{s.name} 發動令咒強制撤離！", "info")
                if "ayaka_evade" in s.ap_buffs: s.hp = min(s.max_hp, s.hp + 8)
            elif (not s.escape_locked) and s.night_action == "flee" and random.random() < s.eff_escape_rate():
                add_log(code, f"🏃 {loc}：{s.name} 提前逃脫！", "info")
                if "ayaka_evade" in s.ap_buffs: s.hp = min(s.max_hp, s.hp + 8)
            else: active_fs.append(s)
        if len(active_fs) >= 2:
            has_hostile = any((active_fs[i].team is None or active_fs[i].team != active_fs[j].team) and not _are_allied(r, active_fs[i].pid, active_fs[j].pid) for i in range(len(active_fs)) for j in range(i + 1, len(active_fs)))
            if has_hostile:
                duels.append({"id": gen_code(), "loc": loc, "pids": [p.pid for p in active_fs], "choices": {}, "targets": {}, "resolved": False, "sudden_death": False, "rivalry_bonus": {}})

    # 未遇敵的專屬 AP 回饋 + 據點夜晚被動效果
    in_duel_pids = {pid for d in duels for pid in d["pids"]}
    for st in r["states"].values():
        if not st.alive: continue
        if st.location in ("柳洞寺", "米雷尼亞城塞"):
            st.mp = min(st.max_mp, st.mp + 10)
        elif st.location in ("新都商業街", "大聖杯祭壇"):
            st.hp = min(st.max_hp, st.hp + 5)
            st.mp = min(st.max_mp, st.mp + 5)
        if st.pid in in_duel_pids: continue
        if "kiri_snipe" in st.ap_buffs: st.mp = min(st.max_mp, st.mp + 10)
        if "kirei_keys" in st.ap_buffs: st.hp = min(st.max_hp, st.hp + 10)
        if "amakusa_pray" in st.ap_buffs: st.hp = min(st.max_hp, st.hp + 8)
        if "ayaka_evade" in st.ap_buffs: st.hp = min(st.max_hp, st.hp + 8)
        if st.master["id"] == "amakusa" and st.master_active:
            st.hp = min(st.max_hp, st.hp + 15); st.mp = min(st.max_mp, st.mp + 15)

    r["duels"] = duels; r["quiet_night"] = (len(duels) == 0)
    if duels:
        r["phase"] = "combat"
        for d in duels:
            add_log(code, f"⚔️ {d['loc']} 爆發戰鬥：{'、'.join(r['states'][pid].name for pid in d['pids'])}！", "combat")
            for i in range(len(d["pids"])):
                for j in range(i + 1, len(d["pids"])):
                    sa, sb = r["states"][d["pids"][i]], r["states"][d["pids"][j]]
                    for kw_a, kw_b, r_msg, ba, bb in SERVANT_RIVALRIES:
                        if kw_a in sa.true_name and kw_b in sb.true_name:
                            d["rivalry_bonus"][sa.pid] = d["rivalry_bonus"].get(sa.pid, 0) + ba
                            d["rivalry_bonus"][sb.pid] = d["rivalry_bonus"].get(sb.pid, 0) + bb
                            add_log(code, r_msg, "win")
                        elif kw_b in sa.true_name and kw_a in sb.true_name:
                            d["rivalry_bonus"][sa.pid] = d["rivalry_bonus"].get(sa.pid, 0) + bb
                            d["rivalry_bonus"][sb.pid] = d["rivalry_bonus"].get(sb.pid, 0) + ba
                            add_log(code, r_msg, "win")
            for pid in d["pids"]:
                p = r["states"][pid]
                if p.is_ai:
                    opps = [r["states"][oid] for oid in d["pids"] if oid != pid and r["states"][oid].alive and (p.team is None or r["states"][oid].team != p.team) and not _are_allied(r, pid, oid)]
                    if opps: d["targets"][pid] = random.choice(opps).pid
                    can_np = (p.mp >= p.np_cost(weather) and p.np_sealed_turns == 0 and (not p.has_kings_contempt or _kings_contempt_unlocked(r, p)))
                    d["choices"][pid] = "np" if (can_np and random.random() < 0.45) else random.choice(["strike", "counter", "ambush"])
        sync_room(code); maybe_resolve_duels(code)
    else: finish_night_to_day(code)

def maybe_resolve_duels(code: str):
    r = ROOMS[code]
    for d in r["duels"]:
        if not d["resolved"] and len(d["choices"]) >= len(d["pids"]):
            d["resolved"] = True; resolve_group_duel(code, d)
    if r["duels"] and all(d["resolved"] for d in r["duels"]):
        r["duels"] = []; finish_night_to_day(code)
    else: sync_room(code)

def resolve_group_duel(code: str, d: dict):
    r = ROOMS[code]
    weather = r.get("weather", "clear")
    alive_pids = [pid for pid in d["pids"] if r["states"][pid].alive]; fled_pids = set()
    for pid in alive_pids:
        if d["choices"].get(pid) == "flee":
            st = r["states"][pid]
            if st.escape_locked: add_log(code, f"🔒 {st.name} 受到控場寶具壓制，無法撤退！", "combat")
            elif st.escaped or (st.master["id"] == "kiritsugu" and st.master_active) or random.random() < st.eff_escape_rate():
                fled_pids.add(pid); add_log(code, f"💨 {st.name} 成功撤退！", "phase")
                if "ayaka_evade" in st.ap_buffs: st.hp = min(st.max_hp, st.hp + 8)
            else: add_log(code, f"⚠️ {st.name} 撤退失敗！", "combat")
    active_pids = [pid for pid in alive_pids if pid not in fled_pids]

    def calc_raw_dmg(st: PlayerState, move: str) -> int:
        if move == "flee": return 0
        if move == "np":
            bond_mult = 1.20 if st.has_bond_np() else 1.0
            next_mult = st.next_np_dmg_mult
            st.next_np_dmg_mult = 1.0
            if st.np_type == "support": return 0
            if st.np_type == "debuff":
                return int(18 * st.np_rank_mult * bond_mult * next_mult) + (5 if st.has_mc("moon_back") else 0)
            np_d = int(55 * st.atk_mult * st.np_rank_mult * bond_mult * next_mult * (1.15 if st.rarity == 5 else 1.0) * (1.12 if st.has_mc("moon_back") else 1.0) * (1.10 if st.has_mc("arctic") else 1.0))
            if "kariya_worm" in st.ap_buffs: np_d = int(np_d * 1.10)
            return np_d
        dmg = int(random.randint(26, 36) * st.atk_mult)
        if st.has_bravery and move == "strike": dmg = int(dmg * 1.10)
        if st.master["id"] == "shirou": dmg = int(dmg * 1.12)
        if st.master["id"] == "kiritsugu" and st.master_active: dmg = int(dmg * 1.25)
        if st.master["id"] == "kariya" and st.master_active: dmg = int(dmg * 1.25)
        if st.master["id"] == "ritsuka" and st.master_active: dmg = int(dmg * 1.25)
        if st.master["id"] == "waver" and st.master_active: dmg = int(dmg * 1.15)
        if st.master["id"] == "aoko" and st.aoko_after_np: dmg = int(dmg * 1.15); st.aoko_after_np = False
        if "aoko_load" in st.ap_buffs: dmg = int(dmg * 1.10)
        if "bazett_rune" in st.ap_buffs: dmg = int(dmg * 1.15)
        if "kirei_keys" in st.ap_buffs: dmg = int(dmg * 1.10)
        if "rin_jewel" in st.ap_buffs: dmg = int(dmg * 1.15)
        if "kuzuki_srv_ap1" in st.ap_buffs: dmg = int(dmg * 1.10)
        if st.ayaka_counter_buff: dmg = int(dmg * 1.12); st.ayaka_counter_buff = False
        if st.master["id"] == "soujuurou" and not st.soujuurou_first_hit_used:
            dmg = int(dmg * 1.20); st.soujuurou_first_hit_used = True
        if st.bond_lv >= 4: dmg = int(dmg * 1.08)
        if st.bond_lv >= 5: dmg = int(dmg * 1.10)
        if st.master["id"] == "waver":
            dmg = int(dmg * (1.0 + min(0.15, (st.alive_rounds // 3) * 0.05)))
        if st.has_mc("royal_brand"): dmg += 8
        if st.has_mc("arctic"): dmg = int(dmg * 1.10)
        return dmg

    def apply_damage_to(target: PlayerState, dmg: int, label: str = ""):
        """統一承傷處理（支援葛木宗一郎副血條吸收與歸零鎖 CD 6）"""
        if dmg <= 0: return
        if target.master["id"] == "kuzuki" and target.kuzuki_on_field and target.kuzuki_hp > 0:
            absorbed = min(target.kuzuki_hp, dmg)
            target.kuzuki_hp -= absorbed
            rem = dmg - absorbed
            if target.kuzuki_hp <= 0:
                target.kuzuki_on_field = False
                target.master_cd = 6
                add_log(code, f"💥【重創撤離】{target.name} 的葛木宗一郎力竭倒下！主動技進入 6 回合冷卻，戰線交還給從者！", "death")
                if rem > 0:
                    target.hp = max(0, target.hp - rem)
            else:
                add_log(code, f"🥊【葛木迎擊】{target.name} 的葛木硬扛 {absorbed} 傷（剩餘 {target.kuzuki_hp}/{target.kuzuki_max_hp}）！", "combat")
        else:
            target.hp = max(0, target.hp - dmg)
        if target.master["id"] == "ayaka_sf" and target.master_active:
            target.ayaka_counter_buff = True

    support_dr_pids = set()
    for pid in active_pids:
        st = r["states"][pid]; mv = d["choices"].get(pid, "strike")
        if mv == "np":
            r["np_casts"] = r.get("np_casts", 0) + 1
            if st.master["id"] == "kuzuki" and st.kuzuki_on_field:
                st.mp = max(0, st.mp - 40)
                st.ap_buffs.add("kuzuki_ult_evade")
                room_broadcast(code, "np_banner", {
                    "name": f"🥊 {st.name}（葛木宗一郎）",
                    "np_name": "無拍子・蛇之擊",
                    "np_type": "attack",
                    "is_skill": True,
                })
                room_broadcast(code, "sfx", {"kind": "np"})
                continue
            is_bond_np = st.has_bond_np()
            st.mp = max(0, st.mp - st.np_cost(weather))
            st.imperial_used = True
            if st.master["id"] == "aoko": st.aoko_after_np = True
            banner_name = f"💞【羈絆寶具】{st.name}" if is_bond_np else st.name
            banner_np = f"《{st.np_name}・共鳴》" if is_bond_np else st.np_name
            room_broadcast(code, "np_banner", {"name": banner_name, "np_name": banner_np, "np_type": st.np_type})
            room_broadcast(code, "sfx", {"kind": "np"})
            if st.np_type == "support":
                heal = 25 + (10 if st.has_mc("moon_back") else 0) + (12 if is_bond_np else 0)
                st.hp = min(st.max_hp, st.hp + heal)
                support_dr_pids.add(pid)
                st.np_buff = True
                opps_sup = [r["states"][oid] for oid in active_pids if oid != pid and r["states"][oid].alive and (st.team is None or r["states"][oid].team != st.team)]
                sup_dmg = int(20 * st.np_rank_mult * (1.20 if is_bond_np else 1.0))
                for o in opps_sup:
                    apply_damage_to(o, sup_dmg)
                    st.dmg_dealt += sup_dmg
                tag = "💞【羈絆輔助寶具】" if is_bond_np else "✨【輔助寶具】"
                add_log(code, f"{tag}{st.name} 解放《{st.np_name}》，回 +{heal} HP、減傷 50%，並震傷敵方 {sup_dmg} 固定傷！", "win")
        elif mv != "flee": st.mp = max(0, st.mp - 5)

    ordered_pids = sorted(active_pids, key=lambda pid: 0 if (d["choices"].get(pid) == "np" and r["states"][pid].np_type == "debuff") else 1)
    for atk_pid in ordered_pids:
        a = r["states"][atk_pid]
        if not a.alive: continue
        ma = d["choices"].get(atk_pid, "strike")
        if ma == "flee" or (ma == "np" and a.np_type == "support" and not (a.master["id"] == "kuzuki" and a.kuzuki_on_field)): continue
        opps = [r["states"][oid] for oid in active_pids if oid != atk_pid and r["states"][oid].alive and (a.team is None or r["states"][oid].team != a.team)]
        if not opps: continue
        chosen_pid = d.get("targets", {}).get(atk_pid)
        b = next((o for o in opps if o.pid == chosen_pid), random.choice(opps))
        mb = d["choices"].get(b.pid, "strike")

        # 葛木宗一郎專屬絕技「無拍子・蛇之擊」
        if ma == "np" and a.master["id"] == "kuzuki" and a.kuzuki_on_field:
            first_hit = b.pid not in a.kuzuki_hit_targets
            a.kuzuki_hit_targets.add(b.pid)
            ult_dmg = 30 + (10 if first_hit else 0)
            if b.fifth_true_block_available:
                b.fifth_true_block_available = False; ult_dmg = 0
                add_log(code, f"🛡️ {b.name} 的【第五真說要素環境用】免疫了【無拍子・蛇之擊】！", "info")
            else:
                apply_damage_to(b, ult_dmg)
                a.dmg_dealt += ult_dmg
                tag = "（初見殺 +10！）" if first_hit else ""
                add_log(code, f"🥊【絕技｜無拍子・蛇之擊】{a.name} 施展暗殺拳擊中 {b.name}，造成 {ult_dmg} 點固傷{tag}！", "combat")
            da = ult_dmg
        else:
            if mb == "np" and b.np_type == "attack" and a.master["id"] == "bazett" and a.master_active:
                if b.fifth_true_block_available:
                    b.fifth_true_block_available = False
                    add_log(code, f"🛡️ {b.name} 的【第五真說要素環境用】免疫了【逆光劍】的 28 固傷！", "info")
                else:
                    apply_damage_to(b, 28); a.dmg_dealt += 28
                    add_log(code, f"🗡️【逆光劍】{a.name} 反制 {b.name} 的攻擊寶具，造成 28 固定傷！", "combat")

            # 靜希草十郎主動「無名的一擊」真實傷害（25，吃第五真說免疫）
            if a.master["id"] == "soujuurou" and a.master_active:
                if b.fifth_true_block_available:
                    b.fifth_true_block_available = False
                    add_log(code, f"🛡️ {b.name} 的【第五真說要素環境用】免疫了【無名的一擊】！", "info")
                else:
                    apply_damage_to(b, 25); a.dmg_dealt += 25
                    add_log(code, f"👊【無名的一擊】{a.name} 無視一切減傷與陣地，對 {b.name} 造成 25 點真實傷害！", "combat")

            if ma == "np" and a.np_type == "debuff":
                da = max(18, calc_raw_dmg(a, "np"))
                if r.get("mana_surge"): da = int(da * 1.2)
                if weather == "mud": da = int(da * 1.15)
                if weather == "fireworks": da = int(da * 1.10)
                if a.has_arrogance and r["round_num"] < 10: da = int(da * 0.95)
                if b.pid in support_dr_pids: da = max(10, int(da * 0.50))
                apply_damage_to(b, da); a.dmg_dealt += da
                if a.has_mc("moon_back"):
                    drained = min(5, b.mp); b.mp -= drained; a.mp = min(a.max_mp, a.mp + drained)
                msg = f"🟣【控場寶具先手】{a.name} 解放《{a.np_name}》，對 {b.name} 造成 {da} 傷！"
                if mb == "np":
                    d["choices"][b.pid] = "counter"; msg += "（⚡ 打斷對手寶具詠唱！）"
                if b.cc_immune_turns > 0:
                    msg += " [目標處於控場免疫]"
                elif b.atlas_cleanse_available:
                    b.atlas_cleanse_available = False; b.mp = min(b.max_mp, b.mp + 10)
                    add_log(code, f"🛡️ {b.name} 觸發【阿特拉斯院制服】，解除控場封印與鎖逃並回 +10 MP！", "info")
                elif b.has_high_mr and random.random() < 0.25:
                    add_log(code, f"✨ {b.name} 的【對魔力・極】彈開逃跑鎖定！", "info")
                else:
                    b.escape_locked = True; b.escaped = False
                    seal_turns = 2 if b.has_divinity else 1
                    b.np_sealed_turns = max(b.np_sealed_turns, seal_turns)
                    b.cc_immune_turns = 1
                    msg += f"（🔒 鎖定逃跑＋🚫 寶具封印 {seal_turns} 回合）"
                add_log(code, msg, "combat")
            else:
                da = calc_raw_dmg(a, ma)
                if ma not in ("np", "flee") and mb not in ("np", "flee"):
                    gil_force = (a.master["id"] == "gil_master" and a.master_active)
                    if gil_force or (RPS_BEATS.get(ma) == mb and not b.has_clairvoyance):
                        da = int(da * (1.7 if a.has_mc("plugsuit") else 1.5))
                        if a.has_swift and ma == "ambush": da = int(da * 1.10)
                    elif (
                        RPS_BEATS.get(mb) == ma
                        and not a.has_clairvoyance
                        and not (a.master["id"] == "tokiomi" and a.master_active)
                        and not (a.master["id"] == "amakusa" and a.master_active)
                        and "kuzuki_self_ap2" not in a.ap_buffs
                    ):
                        da = int(da * 0.5)
                if a.master["id"] == "bazett" and ma == "counter": da = int(da * 1.30)
                if a.has_tactics and (len(active_pids) >= 3 or r.get("mode") == "team7v7"):
                    da = int(da * 1.15)
                    if ma == "np" and chosen_pid == b.pid: da += 10
                if a.np_buff: da *= 2
                if da > 0 and r.get("mana_surge"): da = int(da * 1.2)
                if da > 0 and weather == "fog" and a.servant_class == "Assassin": da = int(da * 1.15)
                if da > 0 and weather == "mud": da = int(da * 1.15)
                if da > 0 and weather == "fireworks": da = int(da * 1.10)
                if da > 0 and d["loc"] in ("冬木大橋", "城郊森林"): da = int(da * 1.10)
                if da > 0 and ma == "ambush" and d["loc"] in ("冬木港", "邊境荒野"): da = int(da * 1.15)
                if da > 0 and a.has_arrogance and r["round_num"] < 10: da = int(da * 0.95)
                if da > 0 and a.master["id"] == "darnic" and a.hp < a.max_hp * 0.5: da = int(da * 1.15)
                if da > 0 and a.servant_class == "Avenger": da = int(da * (1.25 if a.hp < a.max_hp * 0.30 else (1.15 if a.hp < a.max_hp * 0.60 else 1.0)))
                if da > 0 and a.has_beast_auth: da += 5
                da += d.get("rivalry_bonus", {}).get(a.pid, 0)

                # V3.0 單回合「額外固定傷害」統一計算與 45 上限夾斷
                master_flat = 0
                if a.master_active:
                    mid = a.master["id"]
                    if mid == "rin": master_flat += 25
                    elif mid == "tokiomi": master_flat += 15
                    elif mid == "kirei": master_flat += 20
                    elif mid == "wodime": master_flat += 30
                    elif mid == "sisigou": master_flat += 20; b.fortified = False
                    elif mid == "flat": master_flat += 15
                    elif mid == "gil_master": master_flat += 15
                    elif mid == "aoko": master_flat += 25
                    elif mid == "alice": master_flat += 18; b.escape_locked = True
                    elif mid == "touko" and (b.fortified or b.servant_class == "Caster"): master_flat += 30; b.fortified = False
                    elif mid == "waver": master_flat += 10
                if "kiri_snipe" in a.ap_buffs and (b.fortified or b.master_active):
                    master_flat += 20; b.fortified = False
                if "kuzuki_self_ap1" in a.ap_buffs and ma not in ("np", "flee"):
                    master_flat += 12
                if "amakusa_pray" in b.ap_buffs and master_flat > 0:
                    master_flat = max(0, master_flat - 10)
                if master_flat > 0:
                    if b.fifth_true_block_available:
                        b.fifth_true_block_available = False; master_flat = 0
                        add_log(code, f"🛡️ {b.name} 的【第五真說要素環境用】免疫了御主固定傷害！", "info")
                    elif b.has_high_mr: master_flat = max(0, master_flat - 10)
                if master_flat > V3_MAX_EXTRA_FLAT_DMG:
                    master_flat = V3_MAX_EXTRA_FLAT_DMG
                    add_log(code, f"⚖️ [額外固傷已達上限 {V3_MAX_EXTRA_FLAT_DMG}]", "info")
                da += master_flat

                # V3.0 總減傷統一計算與 70% 上限夾斷
                dr_mult = 1.0
                if b.has_fragile and (ma == "strike" or (ma == "np" and a.np_type == "attack")): da = int(da * 1.08)
                if da > 0 and b.pid in support_dr_pids: dr_mult *= 0.50
                ignore_fort = a.has_sabotage or (a.master["id"] in ("aoko", "soujuurou") and a.master_active)
                if da > 0 and b.fortified and not ignore_fort:
                    fort_dr = 0.35 if b.has_territory else 0.50
                    if "rin_jewel" in a.ap_buffs or "casgil_vault" in a.ap_buffs or "kuzuki_srv_ap2" in a.ap_buffs:
                        fort_dr = 1.0 - (1.0 - fort_dr) * 0.5
                    dr_mult *= fort_dr
                if b.servant_class == "Ruler": dr_mult *= 0.85
                if b.master["id"] == "bazett" and mb == "counter": dr_mult *= 0.90
                if b.servant_class == "Berserker" and not b.berserker_first_hit_taken:
                    b.berserker_first_hit_taken = True; dr_mult *= 0.90
                if b.has_iron_will and b.hp < b.max_hp * 0.40: dr_mult *= 0.85
                if b.master["id"] == "shirou" and b.master_active: dr_mult *= 0.35
                if b.master["id"] == "kayneth" and b.master_active: dr_mult *= 0.45
                if b.master["id"] == "hakuno" and b.master_active: dr_mult *= 0.50
                if b.master["id"] == "illya" and b.master_active: dr_mult *= 0.75
                if b.master["id"] == "irisviel" and b.master_active: dr_mult *= 0.80
                if b.master["id"] == "ayaka_sf" and b.master_active: dr_mult *= 0.75
                if "alice_ploy" in b.ap_buffs and b.fortified: dr_mult *= 0.80
                if "kayneth_shield" in b.ap_buffs: dr_mult *= 0.75
                if "tokiomi_poise" in b.ap_buffs: dr_mult *= 0.85
                if "kuzuki_self_ap1" in b.ap_buffs and b.kuzuki_on_field: dr_mult *= 0.85
                if b.bond_lv >= 5: dr_mult *= 0.95

                dr_note = ""
                if (1.0 - dr_mult) > V3_MAX_DR:
                    dr_mult = 1.0 - V3_MAX_DR
                    dr_note = f" [已達減傷上限 {int(V3_MAX_DR*100)}%]"
                da = max(1, int(da * dr_mult))
                if "sisigou_bone" in b.ap_buffs: da = max(1, da - 20)
                if ma == "np" and b.has_high_mr: da = max(1, da - 10)
                if b.has_mc("fifth_true"): da = max(1, da - 5)
                da = max(1, da - b.end_dr)
                if da > 0 and random.random() < a.luck_crit: da = int(da * 1.3)
                apply_damage_to(b, da); a.dmg_dealt += da
                la = f"💥 寶具《{a.np_name}》" if ma == "np" else MOVE_LABELS[ma]
                add_log(code, f"⚔️ {d['loc']}：{a.name}（{la}）對 {b.name} 造成 {da} 傷！{dr_note}", "combat")

        if da > 0 and r.get("bounty_pid") == b.pid:
            if not r.get("bounty_claimed_this_round", False):
                r["bounty_claimed_this_round"] = True
                a.hp = min(a.max_hp, a.hp + 20); a.mp = min(a.max_mp, a.mp + 20); a.bounty_prisms += 20
                add_log(code, f"💰【獵殺令首擊】{a.name} 獲 +20 HP/+20 MP/+20 稜鏡！", "win")
            else:
                a.bounty_prisms += 10; add_log(code, f"💰【獵殺令補刀】{a.name} 獲 +10 稜鏡！", "info")

        if da > 0 and a.master["id"] == "sakura":
            drained_p = min(5, b.mp); b.mp -= drained_p; a.mp = min(a.max_mp, a.mp + drained_p); a.hp = min(a.max_hp, a.hp + 5)
            if "sakura_drain" in a.ap_buffs:
                drained_s = min(10, b.mp); b.mp -= drained_s; a.mp = min(a.max_mp, a.mp + drained_s)
            if a.master_active and b.hp > 0:
                drained_a = min(15, b.mp); b.mp -= drained_a; a.mp = min(a.max_mp, a.mp + drained_a)
                b.np_sealed_turns = max(b.np_sealed_turns, 1)
                add_log(code, f"💜【影之吞噬】{a.name} 吸取了 {b.name} {drained_a} MP，並封印其寶具 1 回合！", "combat")

        if a.master["id"] == "illya" and a.master_active and b.hp > 0 and b.cc_immune_turns == 0:
            b.np_sealed_turns = max(b.np_sealed_turns, 1); b.cc_immune_turns = 1
            add_log(code, f"❄️【銀絲的束縛】{a.name} 封鎖了 {b.name} 的寶具 1 回合！", "combat")

        if da > 0 and b.master["id"] == "kayneth" and b.fortified:
            a.hp = max(0, a.hp - 10); b.dmg_dealt += 10
        if da > 0 and "alice_ploy" in b.ap_buffs and b.fortified:
            a.hp = max(0, a.hp - 10); b.dmg_dealt += 10
        if da > 0 and a.master["id"] == "darnic" and a.master_active:
            sh, sm = min(15, b.hp), min(10, b.mp); b.hp -= sh; b.mp -= sm; a.hp = min(a.max_hp, a.hp + sh); a.mp = min(a.max_mp, a.mp + sm)
        if da > 0 and b.servant_class == "Avenger" and b.hp > 0: b.mp = min(b.max_mp, b.mp + 6)
        if da > 0 and b.has_oblivion and b.hp > 0: b.mp = min(b.max_mp, b.mp + 5)

        if ma == "np" and a.np_type == "attack" and any(k in a.np_target_type for k in ("對界", "對城", "對國")):
            locs, church_name = get_room_locs(r)
            avail_after = [l for l in locs if l not in r["blocked_locations"]]
            if d["loc"] != church_name and d["loc"] not in r["blocked_locations"] and len(avail_after) > 1:
                r["blocked_locations"].add(d["loc"])
                for pid in d["pids"]: r["states"][pid].fortified = False
                add_log(code, f"💥 對界／對城／對國寶具解放！據點「{d['loc']}」封鎖！", "phase")

        for loser, winner in ((b, a), (a, b)):
            if loser.hp <= 0 and loser.alive:
                if loser.touko_doll_available: loser.touko_doll_available, loser.touko_doll_triggered, loser.hp = False, True, 20; add_log(code, f"🪆 {loser.name}【替身人偶】以 20 HP 存活！", "info")
                elif loser.master["id"] == "irisviel" and not loser.irisviel_guts_used and loser.mp >= 25:
                    loser.irisviel_guts_used = True; loser.mp -= 25; loser.hp = 10
                    add_log(code, f"🕊️ {loser.name} 發動【天之衣】，消耗 25 MP 鎖血 10 HP 存活！", "info")
                elif loser.master["id"] == "ayaka_sf" and not loser.ayaka_guts_used:
                    loser.ayaka_guts_used = True; loser.hp = 1
                    add_log(code, f"✨ {loser.name} 觸發【局外人的直覺】，以 1 HP 奇蹟生還！", "info")
                elif loser.guts_available: loser.guts_available, loser.hp = False, 15; add_log(code, f"🔥 {loser.name}【戰鬥續行】15 HP 存活！", "info")
                elif loser.pioneer_available: loser.pioneer_available, loser.hp = False, 15; add_log(code, f"🌟 {loser.name}【星之開拓者】15 HP 存活！", "info")
                elif loser.frag_2004_guts_available: loser.frag_2004_guts_available, loser.hp = False, 10; add_log(code, f"✨ {loser.name} 觸發續行以 10 HP 存活！", "info")
                else:
                    loser.alive = False; r["elim_order"].append(loser.pid); room_broadcast(code, "sfx", {"kind": "death"})
                    add_log(code, f"💀 {loser.name} 退場！（{loser.servant_class}・{loser.true_name}）", "death")
                    if winner.alive:
                        kh = 20 if (winner.master["id"] == "sisigou" and not winner.is_duel_mode) else V3_KILL_REWARD_HP
                        km = 20 if (winner.master["id"] == "sisigou" and not winner.is_duel_mode) else V3_KILL_REWARD_MP
                        winner.hp = min(winner.max_hp, winner.hp + kh); winner.mp = min(winner.max_mp, winner.mp + km)

    for pid in d["pids"]: r["states"][pid].escape_locked = False

def finish_night_to_day(code: str):
    if check_win(code): return
    r = ROOMS[code]; locs, church_name = get_room_locs(r)
    if r["round_num"] % 3 == 0:
        blockable = [l for l in locs if l != church_name and l not in r["blocked_locations"]]
        if blockable: blk = random.choice(blockable); r["blocked_locations"].add(blk); add_log(code, f"🚧 第 {r['round_num']} 夜縮圈！據點「{blk}」已封鎖！", "phase")
    r["round_num"] += 1; r["phase"] = "day"; avail = [l for l in locs if l not in r["blocked_locations"]] or [church_name]
    r["anon_used"] = set()
    r["alliances"] = [al for al in r.get("alliances", []) if al["until_round"] >= r["round_num"]]
    if r["round_num"] % 2 == 1:
        w_key = random.choice(list(WEATHER_POOL.keys()))
        r["weather"] = w_key
        w = WEATHER_POOL[w_key]
        add_log(code, f"🌤️【天氣變化｜{w['name']}】{w['desc']}", "phase")
    weather = r.get("weather", "clear")

    for st in r["states"].values():
        if not st.alive: continue
        if "irisviel_vessel" in st.ap_buffs:
            st.mp = min(st.max_mp, st.mp + 20)
        st.alive_rounds += 1
        # V3.0 每回合白晝補滿 3 AP & 重置單回合狀態
        st.ap = V3_MAX_AP
        st.ap_used_map = {}
        st.ap_buffs = set()
        st.jammed_this_turn = False
        st.healing_halved = False
        if st.jam_immune_turns > 0: st.jam_immune_turns -= 1
        if st.cc_immune_turns > 0: st.cc_immune_turns -= 1
        if st.alive_rounds == 3:
            st.bond_pts += 1; st.bond_gain_this_game += 1
        if weather == "snow":
            st.mp = min(st.max_mp, st.mp + 5)
        if st.master["id"] == "rin": st.mp = min(st.max_mp, st.mp + 5)
        if st.master["id"] == "alice" and st.fortified:
            st.hp = min(st.max_hp, st.hp + 6); st.mp = min(st.max_mp, st.mp + 6)
        if st.master["id"] == "irisviel":
            st.hp = min(st.max_hp, st.hp + 5)
        if st.master["id"] == "kuzuki" and not st.kuzuki_on_field and not st.kuzuki_switched_this_turn and st.kuzuki_hp < st.kuzuki_max_hp:
            st.kuzuki_hp = min(st.kuzuki_max_hp, st.kuzuki_hp + 5)
        st.kuzuki_switched_this_turn = False
        if st.master["id"] == "ayaka_sf" and st.hp < st.max_hp * 0.5:
            st.mp = min(st.max_mp, st.mp + 6)
        if st.has_mc("chaldea"): st.hp = min(st.max_hp, st.hp + 5)
        if st.has_natural_body: st.hp = min(st.max_hp, st.hp + 5)
        if st.has_faith_prot: st.hp = min(st.max_hp, st.hp + 6)
        if st.has_mc("mage_assoc"): st.mp = min(st.max_mp, st.mp + 4)
        if st.has_self_replenish: st.mp = min(st.max_mp, st.mp + 8)
        st.madness_locked_this_turn = (st.has_madness_loss and random.random() < 0.20)
        if st.location in r["blocked_locations"]:
            evac_from = st.location
            st.fortified = False
            st.location = None
            add_log(code, f"💥【陣地崩壞】{st.name} 原先加固的「{evac_from}」因縮圈封鎖，陣地已解除，請重新選擇據點！", "combat")
        elif not st.fortified:
            st.location = None
        st.np_buff = st.escaped = st.escape_locked = st.gathered_intel = st.master_active = False; st.night_action = None
        if st.master_cd > 0: st.master_cd -= 1
        if st.is_ai and not st.location: st.location = random.choice(avail)
    add_log(code, f"☀️ 第 {r['round_num']} 回合早上開始！已補滿 3 AP，請選擇據點與戰術行動。", "phase")
    trigger_random_event(code); sync_room(code)

SERVANT_LORE_MAP = {
    "阿爾托莉雅": "拔出選定之劍的不列顛騎士王，背負王國命運與理想。",
    "吉爾伽美什": "烏魯克最古的英雄王，坐擁天下財寶與開闢天地之劍。",
    "衛宮": "磨礪「正義夥伴」理想的紅衣弓兵，以心象世界投影萬劍。",
    "斯卡哈": "統治異境「影之國」的槍術大師，弒神與培養無數英雄之師。",
    "伊斯坎達爾": "馳騁歐亞大陸的馬其頓征服王，以豪邁胸襟率領王之軍勢。",
    "梅林": "阿瓦隆的冠位花之魔術師，愛看熱鬧卻又引導星之命運。",
    "山之翁": "暗殺教團初代首領，敲響晚鐘宣告死亡的幽谷老人。",
    "赫拉克勒斯": "希臘神話最偉大的半神大英雄，憑藉剛力與不屈突破十二試煉。",
    "貞德": "受神諭引導的奧爾良聖女，高舉旗幟守護眾生與秩序。",
    "貞德〔Alter〕": "因復仇願望誕生的黑焰龍之魔女，誓言焚盡一切虛偽。",
    "庫・丘林": "阿爾斯特的光之子，手持必中之魔槍馳騁戰場的豪爽槍兵。",
    "摩根": "統治妖精國不列顛的冬之女王，以壓倒性魔術編織統治。",
    "項羽": "西楚霸王，以機關兵之軀與預知未來之眼力能扛鼎的武將。",
    "奧斯曼狄斯": "埃及神王法老，駕馭太陽船與大神殿俯瞰凡塵。",
    "恩奇都": "神明所造的天之鎖，英雄王唯一認定並肩的摯友。",
    "織田信長": "第六天魔王，以火槍陣與革新之焰顛覆戰國時代。",
    "沖田總司": "新選組一番隊組長，憑藉神速無明三段突刺聞名的劍客。",
    "諸葛孔明": "蜀漢丞相與天才軍師，以石兵八陣與忠誠名垂青史。",
    "司馬懿": "魏晉權謀之主，擅長隱忍與推演大局的宿敵軍師。",
    "兩儀式": "擁有直死之魔眼的少女，能看穿並切斷萬物之死線。",
    "理查一世": "英格蘭的獅心王，崇敬騎士王、豪放高歌的熱血王者。",
    "美狄亞": "科爾基斯的背叛魔女，以神代魔術編織陣地與陷阱。",
    "美杜莎": "戈爾貢三姊妹末妹，騎乘天馬珀伽索斯的沉默守護者。",
    "瑪修": "迦勒底的盾兵少女，承繼圓桌之盾守護前輩與人理。",
}

def _get_servant_intro(name: str, cls_name: str, np_name: str = "") -> str:
    for kw, text in SERVANT_LORE_MAP.items():
        if kw in name:
            return text
    if np_name and np_name != "固有寶具" and "固有寶具" not in np_name:
        return f"持寶具《{np_name}》現界之英靈 {name}。"
    return f"回應聖杯召喚現界的傳說英靈「{name}」。"

@app.route("/")
def index():
    pool = load_fgo_pool()
    all_servants_lite = [
        {
            "name": s["name"],
            "cls": s["class"],
            "rarity": s["rarity"],
            "art": s.get("art_url", ""),
            "desc": _get_servant_intro(s["name"], s["class"], s.get("np", "")),
        }
        for s in pool
    ]
    return render_template(
        "index.html",
        relic_pool=RELIC_POOL,
        relic_price=RELIC_PRICE,
        master_pool=MASTER_POOL,
        bond_pool=BOND_RELICS,
        servant_total=len(pool),
        all_servants=all_servants_lite,
        all_titles=ALL_TITLES,
    )

@socketio.on("save_transfer")
def on_save_transfer(data):
    pw = (data.get("password") or "").strip()
    existing_code = (data.get("code") or "").strip().upper()
    if len(pw) < 4: return emit("transfer_result", {"ok": False, "msg": "密碼至少需要 4 個字元！"})
    is_creator = (existing_code == CREATOR_CODE and pw == CREATOR_PW)
    wins, games, reveals = int(data.get("wins", 0)), int(data.get("games", 0)), int(data.get("reveals", 0))
    acc_data = {
        "name": (data.get("name") or "無名御主").strip()[:16],
        "prisms": max(9999, int(data.get("prisms", 0))) if is_creator else int(data.get("prisms", 0)),
        "relics": _all_relic_ids() if is_creator else list(data.get("relics") or []),
        "wins": wins, "games": games, "reveals": reveals,
        "bond_pts": data.get("bond_pts") or {},
        "is_creator": is_creator,
        "title": _compute_title(wins, games, reveals, is_creator),
    }
    if existing_code:
        if is_creator:
            _db_set_account(CREATOR_CODE, {"pw_hash": _hash_pw(CREATOR_PW), "data": acc_data})
            return emit("transfer_result", {"ok": True, "mode": "save", "code": CREATOR_CODE, "data": acc_data, "msg": f"👑 製作者帳號已同步！已自動解鎖全部 {len(RELIC_POOL)} 種聖遺物！"})
        old = _db_get_account(existing_code)
        if old and old.get("pw_hash") == _hash_pw(pw):
            old["data"] = acc_data
            if _db_set_account(existing_code, old):
                return emit("transfer_result", {"ok": True, "mode": "save", "code": existing_code, "data": acc_data, "msg": f"✅ 已同步最新進度至引繼碼：{existing_code}"})
    code = _gen_transfer_code()
    while _db_get_account(code) is not None: code = _gen_transfer_code()
    if _db_set_account(code, {"pw_hash": _hash_pw(pw), "data": acc_data}):
        emit("transfer_result", {"ok": True, "mode": "save", "code": code, "data": acc_data, "msg": f"✅ 引繼碼已生成：{code}\n（請妥善保存代碼與密碼！）"})
    else:
        emit("transfer_result", {"ok": False, "msg": "雲端資料庫連線失敗，請稍後再試。"})

@socketio.on("load_transfer")
def on_load_transfer(data):
    code = (data.get("code") or "").strip().upper()
    pw = (data.get("password") or "").strip()
    if not code or not pw: return emit("transfer_result", {"ok": False, "msg": "請輸入完整的引繼碼與密碼！"})
    if code == CREATOR_CODE and pw == CREATOR_PW:
        old = _db_get_account(CREATOR_CODE) or {}
        d = old.get("data", {})
        d["is_creator"] = True; d["title"] = CREATOR_TITLE; d["relics"] = _all_relic_ids(); d["prisms"] = max(9999, int(d.get("prisms", 9999))); d["name"] = d.get("name") or "創世者"
        _db_set_account(CREATOR_CODE, {"pw_hash": _hash_pw(CREATOR_PW), "data": d})
        return emit("transfer_result", {"ok": True, "mode": "load", "code": CREATOR_CODE, "data": d, "msg": f"👑 歡迎回來，{CREATOR_TITLE}！\n已自動同步全部 {len(RELIC_POOL)} 種聖遺物與全圖鑑！"})
    acc = _db_get_account(code)
    if not acc: return emit("transfer_result", {"ok": False, "msg": "找不到此引繼碼！"})
    if acc.get("pw_hash") != _hash_pw(pw): return emit("transfer_result", {"ok": False, "msg": "密碼錯誤！"})
    d = acc.get("data", {})
    d["title"] = _compute_title(int(d.get("wins", 0)), int(d.get("games", 0)), int(d.get("reveals", 0)), bool(d.get("is_creator", False)))
    emit("transfer_result", {"ok": True, "mode": "load", "code": code, "data": d, "msg": f"🎉 繼承成功！歡迎回來，{d.get('title','')} {d.get('name', '御主')}！"})

@socketio.on("list_rooms")
def on_list_rooms(): emit_lobby_list()

@socketio.on("rejoin_room")
def on_rejoin_room(data):
    code, pid = (data.get("code") or "").strip().upper(), data.get("pid")
    r = ROOMS.get(code)
    if not r or not pid: return
    m = next((x for x in r["members"] if x["pid"] == pid), None)
    if m: m["sid"] = request.sid; SID_TO_ROOM[request.sid] = (code, pid); join_room(code); emit("joined_room", {"code": code, "pid": pid}); sync_room(code)

@socketio.on("create_room")
def on_create_room(data):
    name, pid, code = (data.get("name") or "無名御主").strip()[:16], data.get("pid") or request.sid, gen_code()
    title = (data.get("title") or "").strip()[:20]
    pref_master = (data.get("preferred_master") or "").strip() if title == CREATOR_TITLE else ""
    mode = "team7v7" if data.get("mode") == "team7v7" else "ffa"
    ROOMS[code] = {
        "code": code, "mode": mode, "max_players": 14 if mode == "team7v7" else 7,
        "host_pid": pid, "host_name": name,
        "members": [{"pid": pid, "name": name, "title": title, "sid": request.sid, "is_ai": False, "relic": data.get("relic"), "preferred_master": pref_master, "team": "red" if mode == "team7v7" else None, "bond_pts": data.get("bond_pts") or {}}],
        "states": {}, "started": False, "phase": "lobby", "round_num": 1,
        "weather": "clear", "alliances": [], "betrayers": set(), "anon_used": set(),
        "blocked_locations": set(), "elim_order": [], "duels": [], "chats": [],
        "bounty_pid": None, "bounty_claimed_this_round": False, "mana_surge": False, "quiet_night": False, "np_casts": 0,
        "logs": [{"text": f"🌸 {title}{name} 開設了房間（房號：{code}）！", "kind": "phase"}],
    }
    SID_TO_ROOM[request.sid] = (code, pid); join_room(code)
    emit("joined_room", {"code": code, "pid": pid}); emit_lobby_list(); sync_room(code)

@socketio.on("join_room_req")
def on_join_room(data):
    code, name, pid = (data.get("code") or "").strip().upper(), (data.get("name") or "無名御主").strip()[:16], data.get("pid") or request.sid
    title = (data.get("title") or "").strip()[:20]
    pref_master = (data.get("preferred_master") or "").strip() if title == CREATOR_TITLE else ""
    r = ROOMS.get(code)
    if not r: return emit("error_msg", {"msg": "找不到該結界房間。"})
    existing = next((m for m in r["members"] if m["pid"] == pid), None)
    if existing:
        existing["sid"], existing["name"], existing["title"], existing["preferred_master"] = request.sid, name, title, pref_master
        SID_TO_ROOM[request.sid] = (code, pid); join_room(code)
        emit("joined_room", {"code": code, "pid": pid}); emit_lobby_list(); sync_room(code); return
    if r["started"] or len(r["members"]) >= r.get("max_players", 7): return emit("error_msg", {"msg": "該房間已滿人或已開戰。"})
    team = ("red" if sum(1 for x in r["members"] if x.get("team") == "red") <= sum(1 for x in r["members"] if x.get("team") == "black") else "black") if r.get("mode") == "team7v7" else None
    r["members"].append({"pid": pid, "name": name, "title": title, "sid": request.sid, "is_ai": False, "relic": data.get("relic"), "preferred_master": pref_master, "team": team, "bond_pts": data.get("bond_pts") or {}})
    add_log(code, f"⚔️ {title}{name} 加入了聖杯戰爭！", "info")
    SID_TO_ROOM[request.sid] = (code, pid); join_room(code)
    emit("joined_room", {"code": code, "pid": pid}); emit_lobby_list(); sync_room(code)

@socketio.on("add_ai")
def on_add_ai(data):
    code = data.get("code"); r = ROOMS.get(code)
    if not r or r["started"] or len(r["members"]) >= r.get("max_players", 7): return
    team = ("red" if sum(1 for x in r["members"] if x.get("team") == "red") <= sum(1 for x in r["members"] if x.get("team") == "black") else "black") if r.get("mode") == "team7v7" else None
    ai_name = f"{'紅AI' if team == 'red' else ('黑AI' if team == 'black' else 'AI')}・{random.choice(['阿爾法','貝塔','伽瑪','德爾塔','伊普西隆','澤塔','伊塔'])}"
    r["members"].append({"pid": f"AI_{gen_code()}", "name": ai_name, "title": "", "sid": None, "is_ai": True, "relic": None, "team": team, "bond_pts": {}})
    add_log(code, f"🤖 已加入 {ai_name}。", "info"); emit_lobby_list(); sync_room(code)

@socketio.on("fill_ai")
def on_fill_ai(data):
    code = data.get("code"); r = ROOMS.get(code)
    if not r or r["started"]: return
    added = 0
    while len(r["members"]) < r.get("max_players", 7):
        team = ("red" if sum(1 for x in r["members"] if x.get("team") == "red") <= sum(1 for x in r["members"] if x.get("team") == "black") else "black") if r.get("mode") == "team7v7" else None
        ai_name = f"{'紅AI' if team == 'red' else ('黑AI' if team == 'black' else 'AI')}・{random.choice(['阿爾法','貝塔','伽瑪','德爾塔','伊普西隆','澤塔','伊塔'])}"
        r["members"].append({"pid": f"AI_{gen_code()}", "name": ai_name, "title": "", "sid": None, "is_ai": True, "relic": None, "team": team, "bond_pts": {}})
        added += 1
    if added: add_log(code, f"🤖 已自動召喚 {added} 騎 AI 御主填滿陣容！", "info"); emit_lobby_list(); sync_room(code)

@socketio.on("start_game")
def on_start_game(data):
    code = data.get("code"); r = ROOMS.get(code)
    if not r or r["started"] or len(r["members"]) < 2: return emit("error_msg", {"msg": "至少需要 2 位御主才能開戰！"})
    pool = load_fgo_pool(); buckets = {}
    for s in pool: buckets.setdefault(s["class"], []).append(s)

    relic_by_id = {rel["id"]: rel for rel in RELIC_POOL}
    used_classes, used_master_ids = set(), set()
    r["started"], r["phase"] = True, "equip"
    picks = []
    for m in r["members"]:
        rel = relic_by_id.get(m.get("relic") or "")
        avail_masters = [md for md in MASTER_POOL if md["id"] not in used_master_ids] or list(MASTER_POOL)
        target_mid = rel.get("master_id") if rel else None
        pref_mid = m.get("preferred_master") or ""
        master_data = None
        if pref_mid and m.get("title") == CREATOR_TITLE:
            master_data = next((md for md in avail_masters if md["id"] == pref_mid), None)
        if not master_data and target_mid and random.random() < rel.get("master_rate", 0.55):
            master_data = next((md for md in avail_masters if md["id"] == target_mid), None)
        if not master_data: master_data = random.choice(avail_masters)
        used_master_ids.add(master_data["id"])

        avail_c = [c for c in buckets if c not in used_classes] or list(buckets.keys())
        kws = rel.get("keywords", []) if rel else []
        s_rate = rel.get("servant_rate", 0.45) if rel else 0.45
        matched = [s for c in avail_c for s in buckets[c] if any(kw in s["name"] for kw in kws)] if kws else []
        chosen = random.choice(matched).copy() if (matched and random.random() < s_rate) else random.choice(buckets[random.choice(avail_c)]).copy()
        used_classes.add(chosen["class"])
        picks.append((m, master_data, chosen))

    def _enrich(item):
        m, master_data, chosen = item
        if chosen.get("id"): chosen.update(fetch_servant_detail(chosen["id"], chosen["class"]))
        return m, master_data, chosen

    with ThreadPoolExecutor(max_workers=min(7, len(picks))) as ex: enriched = list(ex.map(_enrich, picks))
    is_duel = (r.get("mode") != "team7v7" and len(r["members"]) == 2)
    for m, master_data, chosen in enriched:
        bmap = m.get("bond_pts") or {}
        b_pts = int(bmap.get(chosen["name"], 0))
        st = PlayerState(m["pid"], m["name"], m["sid"], m["is_ai"], chosen, master_data, is_duel_mode=is_duel, team=m.get("team"), title=m.get("title", ""), bond_pts=b_pts)
        if st.special_saint_graph == "grand": add_log(code, f"👑【冠位靈基降臨】{st.name} 喚出了超越常理的靈基！", "win")
        elif st.special_saint_graph == "alter": add_log(code, f"🖤【黑化靈基降臨】{st.name} 染上了黑泥的氣息！", "death")
        for bm_id, bs_kw, b_msg, b_hp, b_mp in BOND_PAIRS:
            if st.master["id"] == bm_id and bs_kw in st.true_name:
                st.max_hp += b_hp; st.hp += b_hp; st.max_mp += b_mp; st.mp += b_mp
                add_log(code, f"{b_msg}（{st.name} 開局 +{b_hp}HP/+{b_mp}MP）", "win")
        if m["is_ai"]:
            st.mystic_code = random.choice(st.mystic_choices)
            if st.mystic_code["id"] == "atlas": st.atlas_cleanse_available = True
            elif st.mystic_code["id"] == "fifth_true": st.fifth_true_block_available = True
            elif st.mystic_code["id"] == "frag_2004": st.frag_2004_guts_available = True
        r["states"][m["pid"]] = st
    add_log(code, "🧥 契約召喚完成！請選擇你的常駐魔術禮裝（三選一）。", "phase"); emit_lobby_list(); sync_room(code)

@socketio.on("pick_mc")
def on_pick_mc(data):
    code, pid, mc_id = data.get("code"), data.get("pid"), data.get("mc_id"); r = ROOMS.get(code)
    if not r or r["phase"] != "equip": return
    st = r["states"].get(pid)
    if not st or st.mystic_code: return
    chosen = next((x for x in st.mystic_choices if x["id"] == mc_id), None)
    if not chosen: return
    st.mystic_code = chosen
    if chosen["id"] == "royal_brand": st.max_mp += 10; st.mp = min(st.max_mp, st.mp + 10)
    elif chosen["id"] == "atlas": st.atlas_cleanse_available = True
    elif chosen["id"] == "fifth_true": st.fifth_true_block_available = True
    elif chosen["id"] == "frag_2004": st.frag_2004_guts_available = True
    if all(s.mystic_code for s in r["states"].values()):
        r["phase"] = "day"; locs, _ = get_room_locs(r); avail = [l for l in locs if l not in r["blocked_locations"]]
        for s in r["states"].values():
            if s.is_ai: s.location = random.choice(avail)
        add_log(code, "☀️ 第 1 回合早上開始！已發放 3 AP，請選擇今晚要前往的據點。", "phase")
    sync_room(code)

@socketio.on("pick_loc")
def on_pick_loc(data):
    code, pid, loc = data.get("code"), data.get("pid"), data.get("loc"); r = ROOMS.get(code)
    if not r or r["phase"] != "day": return
    st = r["states"].get(pid)
    if not st or not st.alive: return
    if st.location in r["blocked_locations"]:
        st.fortified = False
        st.location = None
    if st.fortified and st.location and st.location not in r["blocked_locations"] and loc != st.location:
        return emit("error_msg", {"msg": "陣地加固中無法移動！請點擊目前所在的據點「確認留守」。"})
    st.location = loc; sync_room(code)
    if all(s.location for s in r["states"].values() if s.alive): advance_to_night(code)

# ==========================================
# V3.0 新增：3 AP 御主戰術指令事件（含全 27 位御主）
# ==========================================
@socketio.on("master_ap_action")
def on_master_ap_action(data):
    code = data.get("code"); pid = data.get("pid"); aid = data.get("action_id")
    r = ROOMS.get(code); st = r["states"].get(pid) if r else None
    if not st or not st.alive or r["phase"] != "day": return

    common_cfg = V3_COMMON_AP_ACTIONS.get(aid)
    ex1_cfg = MASTER_AP_ACTIONS.get(st.master["name"])
    ex2_cfg = MASTER_AP_ACTIONS_2.get(st.master["name"])
    ex_cfg = ex1_cfg if (ex1_cfg and ex1_cfg["id"] == aid) else (ex2_cfg if (ex2_cfg and ex2_cfg["id"] == aid) else None)
    kz_cfg = KUZUKI_AP_ACTIONS.get(aid) if st.master["id"] == "kuzuki" else None
    if kz_cfg:
        if aid.startswith("kuzuki_srv_") and st.kuzuki_on_field:
            return emit("error_msg", {"msg": "此指令僅限「從者在場」時使用！"})
        if aid.startswith("kuzuki_self_") and not st.kuzuki_on_field:
            return emit("error_msg", {"msg": "此指令僅限「葛木親自上場」時使用！"})
    if not common_cfg and not ex_cfg and not kz_cfg:
        return emit("error_msg", {"msg": "無效的戰術指令。"})

    if aid == "touko_repair":
        if st.touko_repaired:
            return emit("error_msg", {"msg": "【備用人偶檢修】每場對局只能購買／使用一次！"})
        if not st.touko_doll_triggered:
            return emit("error_msg", {"msg": "【備用人偶檢修】需先觸發被動【替身人偶】救命後才能購買！"})
        if st.touko_doll_available:
            return emit("error_msg", {"msg": "目前【替身人偶】仍在可用狀態，無需檢修。"})

    cfg = common_cfg if common_cfg else (kz_cfg if kz_cfg else ex_cfg)
    need_ap = cfg["ap"]
    limit = cfg.get("limit_per_turn", 1)
    if st.ap < need_ap: return emit("error_msg", {"msg": f"AP 不足（需要 {need_ap} AP）。"})
    if st.ap_used_map.get(aid, 0) >= limit: return emit("error_msg", {"msg": "此指令本回合已達使用上限。"})
    if st.mp < cfg.get("mp_cost", 0): return emit("error_msg", {"msg": f"MP 不足（需要 {cfg['mp_cost']} MP）。"})
    if st.hp <= cfg.get("hp_cost", 0): return emit("error_msg", {"msg": "HP 不足，無法承受消耗。"})

    st.ap -= need_ap
    st.mp -= cfg.get("mp_cost", 0)
    st.hp -= cfg.get("hp_cost", 0)
    st.ap_used_map[aid] = st.ap_used_map.get(aid, 0) + 1

    msg = ""
    if aid == "bond":
        gain = 2 if _is_bond_pair(st.master["id"], st.true_name) else 1
        st.bond_pts += gain; st.bond_gain_this_game += gain
        st.bond_lv, b_title = get_bond_level(st.bond_pts)
        emit("bond_update", {"servant_name": st.true_name, "points": st.bond_pts})
        prompt = SERVANT_BOND_PROMPT.format(
            servant_name=st.true_name,
            servant_class=st.servant_class,
            master_name=st.master["name"],
        )
        reply = ai_text(
            prompt,
            f"目前羈絆等級：Lv.{st.bond_lv}（{b_title}），現在地點：{st.location or '據點'}。請說一句回應御主的話。",
            "「……嗯，我聽到了。接下來的戰鬥也交給我吧，御主。」",
        )
        msg = f"{reply}\n\n（跨局羈絆 +{gain}！目前 {st.bond_pts} pt・Lv.{st.bond_lv} {b_title}）"
    elif aid == "supply":
        st.mp = min(st.max_mp, st.mp + 18)
        msg = "消耗 12 HP，為從者回復 +18 MP！"
    elif aid == "scan":
        loc = data.get("loc") or ""
        if not loc: st.ap += need_ap; st.mp += 5; st.ap_used_map[aid] -= 1; return emit("error_msg", {"msg": "請先在下拉選單選擇要探測的據點！"})
        others_here = [p for p in r["states"].values() if p.alive and p.pid != pid and p.location == loc]
        msg = f"據點「{loc}」探測結果：{'似乎有其他御主的氣息！' if others_here else '目前一片寂靜，無人在此。'}"
    elif aid == "evade":
        st.ap_buffs.add("evade"); msg = "本回合遭遇戰撤退成功率 +15%！"
    elif aid == "heal":
        st.hp = min(st.max_hp, st.hp + 18); msg = "耗 15 MP，緊急回復 +18 HP！"
    elif aid == "jam":
        tid = data.get("target_pid") or ""
        t = r["states"].get(tid)
        if not t or not t.alive or t.pid == pid: st.ap += need_ap; st.mp += 10; st.ap_used_map[aid] -= 1; return emit("error_msg", {"msg": "請先選擇要干擾的對手！"})
        if t.jam_immune_turns > 0: msg = f"{t.name} 處於干擾免疫冷卻中，本次干擾無效。"
        else:
            t.jammed_this_turn = True; t.jam_immune_turns = 1
            msg = f"已干擾 {t.name}（本回合無法夜間偵察或加固）！"
    elif aid == "touko_repair":
        st.touko_doll_available = True; st.touko_repaired = True
        msg = "已修復 1 次【替身人偶】（本場檢修額度已用罄，無法再次購買）！"
    elif aid == "soujuurou_breath":
        st.hp = min(st.max_hp, st.hp + 10)
        if st.soujuurou_first_hit_used: st.soujuurou_first_hit_used = False; msg = "回復 +10 HP 並重置【山野的直覺】！"
        else: st.ap_buffs.add("soujuurou_evade"); msg = "回復 +10 HP，本回合撤退率 +15%！"
    elif aid == "illya_sync":
        st.mp = min(st.max_mp, st.mp + 25); msg = "消耗 15 HP，回復 +25 MP！"
    elif aid == "kariya_worm":
        st.mp = min(st.max_mp, st.mp + 25); st.ap_buffs.add("kariya_worm"); msg = "自損 12 HP，回復 +25 MP 且本回合寶具 +10%！"
    elif aid == "tokiomi_poise":
        if st.mp >= st.max_mp * 0.6: st.ap_buffs.add("tokiomi_poise"); msg = "本回合獲得全減傷 15%！"
        else: st.mp = min(st.max_mp, st.mp + 12); msg = "回復 +12 MP！"
    elif aid == "darnic_supply":
        if st.hp < st.max_hp * 0.5: st.hp = min(st.max_hp, st.hp + 12); msg = "回復 +12 HP！"
        else: st.mp = min(st.max_mp, st.mp + 10); msg = "回復 +10 MP！"
    elif aid == "ritsuka_cheer":
        st.hp = min(st.max_hp, st.hp + 8); st.mp = min(st.max_mp, st.mp + 8); st.ap_buffs.add("ritsuka_cheer"); msg = "回復 +8 HP / +8 MP，撤退率 +10%！"
    elif aid == "casgil_vault":
        st.mp = min(st.max_mp, st.mp + 15); st.ap_buffs.add("casgil_vault"); msg = "回復 +15 MP，本回合無視對手 50% 陣地減傷！"
    elif aid == "waver_notes":
        others = [p for p in r["states"].values() if p.alive and p.pid != pid]
        if others:
            t = random.choice(others)
            msg = f"戰術筆記：{t.name} 為【{t.servant_class}】（HP {'≥' if t.hp >= t.max_hp*0.5 else '<'} 50%）！"
        else: msg = "場上無其他存活對手。"
    elif aid == "elmelloi_deduce":
        loc = data.get("loc") or ""
        if not loc: st.ap += need_ap; st.ap_used_map[aid] -= 1; return emit("error_msg", {"msg": "請先選擇要推演的據點！"})
        others_here = [p for p in r["states"].values() if p.alive and p.pid != pid and p.location == loc]
        msg = f"戰術推演「{loc}」：{'有其他御主在此！' if others_here else '目前無人在此。'}"
    elif aid == "wodime_star":
        loc = data.get("loc") or ""
        if not loc: st.ap += need_ap; st.mp += 10; st.ap_used_map[aid] -= 1; return emit("error_msg", {"msg": "請先選擇要觀測的據點！"})
        cnt = sum(1 for p in r["states"].values() if p.alive and p.pid != pid and p.location == loc)
        msg = f"星辰觀測「{loc}」：目前共有 {cnt} 位對手在此！"
    elif aid == "flat_hack":
        st.mp = min(st.max_mp, st.mp + 10)
        for p in r["states"].values():
            if p.alive and p.pid != pid: p.healing_halved = True
        msg = "使對手本回合回復效果減半，並回復自身 +10 MP！"
    elif aid == "irisviel_heal":
        st.hp = min(st.max_hp, st.hp + 12); st.mp = min(st.max_mp, st.mp + 4)
        msg = "銀線治癒：回復 +12 HP / +4 MP！"
    elif aid == "irisviel_vessel":
        st.ap_buffs.add("irisviel_vessel")
        st.next_np_dmg_mult = max(st.next_np_dmg_mult, 1.15)
        msg = "聖杯之器・過載：本回合結束回復 +20 MP，下回合寶具傷害 +15%！"
    elif aid == "kuzuki_srv_ap1":
        st.hp = min(st.max_hp, st.hp + 8)
        st.kuzuki_hp = min(st.kuzuki_max_hp, st.kuzuki_hp + 8)
        st.ap_buffs.add("kuzuki_srv_ap1")
        msg = "背後掩護：從者與葛木各回復 +8 HP，本回合普攻 +10%！"
    elif aid == "kuzuki_srv_ap2":
        st.np_sealed_turns = 0; st.escape_locked = False
        st.ap_buffs.add("kuzuki_srv_ap2")
        msg = "無拍子・牽制：已解除寶具封印與鎖逃，本回合無視對手 50% 陣地減傷！"
    elif aid == "kuzuki_self_ap1":
        st.ap_buffs.add("kuzuki_self_ap1")
        msg = "強化魔術：本回合葛木減傷 15%，且普通攻擊額外 +12 固傷！"
    elif aid == "kuzuki_self_ap2":
        st.ap_buffs.add("kuzuki_self_ap2")
        msg = "蛇・架勢：本回合葛木無視猜拳克制不利，撤退率 +15%！"
    elif aid == "ayaka_evade":
        st.ap_buffs.add("ayaka_evade")
        msg = "危機迴避：本回合撤退率 +15%，若成功撤退或未遇敵額外 +8 HP！"
    elif aid == "ayaka_belief":
        if st.hp < st.max_hp * 0.5:
            st.mp = min(st.max_mp, st.mp + 5)
        st.np_sealed_turns = 0; st.escape_locked = False
        st.next_np_dmg_mult = max(st.next_np_dmg_mult, 1.12)
        msg = "真實的信念：解除寶具封印與鎖逃，本回合寶具傷害 +12%！"
    elif aid == "rin_dual_charge":
        gain = 20 if st.mp < st.max_mp * 0.5 else 12
        st.mp = min(st.max_mp, st.mp + gain)
        msg = f"雙重魔力充填：回復 +{gain} MP！"
    elif aid == "illya_ruby_pray":
        st.hp = min(st.max_hp, st.hp + 12)
        if st.np_sealed_turns > 0: st.np_sealed_turns = max(0, st.np_sealed_turns - 1)
        msg = "紅寶石祈願：回復 +12 HP，並解除 1 回合寶具封印！"
    elif aid == "ritsuka_resonance":
        st.hp = min(st.max_hp, st.hp + 6); st.mp = min(st.max_mp, st.mp + 6)
        msg = "令咒共鳴：回復 +6 HP / +6 MP！"
    elif aid == "waver_memo":
        alive_cnt = sum(1 for p in r["states"].values() if p.alive)
        msg = f"軍師備忘：目前第 {r['round_num']} 回合、場上存活 {alive_cnt} 人、自身已存活 {st.alive_rounds} 回合。"
    elif aid == "kirei_gauge":
        others = [p for p in r["states"].values() if p.alive and p.pid != pid]
        if others:
            t = random.choice(others)
            pct = int((t.mp / max(1, t.max_mp)) * 100)
            msg = f"愉悅的測算：{t.name} 目前剩餘魔力約 {pct}%！"
        else:
            msg = "場上無其他存活對手。"
    elif aid == "elmelloi_lecture":
        others = [p for p in r["states"].values() if p.alive and p.pid != pid and p.location]
        if others:
            t = random.choice(others)
            msg = f"教室講評：{t.name} 目前位於「{t.location}」！"
        else:
            msg = "目前還沒有對手選定據點。"
    elif aid == "sakura_eclipse":
        tid = data.get("target_pid") or ""
        t = r["states"].get(tid)
        if not t or not t.alive or t.pid == pid:
            st.ap += need_ap; st.mp += cfg.get("mp_cost", 0); st.ap_used_map[aid] -= 1
            return emit("error_msg", {"msg": "請先選擇要侵蝕的對手！"})
        t.healing_halved = True
        msg = f"闇影侵蝕：已使 {t.name} 本回合休整回復減半！"
    else:
        st.ap_buffs.add(aid)
        msg = f"已啟動【{cfg['name']}】，效果將於本回合生效！"

    emit("private_msg", {"title": f"⚡ 戰術指令【{cfg['name']}】", "body": f"{msg}\n（剩餘 AP：{st.ap}/{V3_MAX_AP}）"})
    sync_room(code)

@socketio.on("night_action")
def on_night_action(data):
    code, pid, act = data.get("code"), data.get("pid"), data.get("action"); r = ROOMS.get(code)
    if not r or r["phase"] != "night": return
    st = r["states"].get(pid)
    if not st or not st.alive: return
    if st.jammed_this_turn and act in ("scout", "fortify"):
        return emit("error_msg", {"msg": "你本回合遭到【魔術干擾】，無法進行「夜間偵察」或「加固」！"})
    weather = r.get("weather", "clear")
    if act == "church_chat":
        st.night_action = "church_chat"; hg, mg = (15, 20) if st.master["id"] == "kirei" else (7, 10)
        st.hp, st.mp = min(st.max_hp, st.hp + hg), min(st.max_mp, st.mp + mg)
        story = ai_text(KOTOMINE_PROMPT, f"請講述從者「{st.true_name}」（職階：{st.servant_class}）的真實歷史或神話宿命。", f"「……歡迎來到聖教會。你身邊那位名為『{st.true_name}』。……愉悅吧。」")
        emit("private_msg", {"title": f"🙏 神父聊天 (+{hg}HP / +{mg}MP)", "body": story})
    elif act == "church_quit": st.night_action, st.alive = "church_quit", False; r["elim_order"].append(st.pid); add_log(code, f"⛪ {st.name} 退場。", "death")
    elif act == "scout":
        st.night_action = "scout"
        others = [s for s in r["states"].values() if s.alive and s.pid != pid and (st.team is None or s.team != st.team)]
        fog_fail = (
            st.master["id"] not in ("wodime", "elmelloi2", "soujuurou")
            and not st.has_outer_realm
            and (
                (weather == "fog" and random.random() < 0.50)
                or (weather == "fireworks" and random.random() < 0.15)
            )
        )
        if not others: emit("private_msg", {"title": "🔭 夜間偵察", "body": "今晚周圍一片寂靜，沒有可偵察的對手。"})
        elif fog_fail:
            emit("private_msg", {"title": "🎆 偵察受阻", "body": "煙火與濃霧交錯，你在夜色中失去了目標的蹤影！"})
        else:
            if st.master["id"] == "wodime": st.mp = min(st.max_mp, st.mp + 8)
            t = random.choice(others)
            hp_info = f"❤️ 剩餘血量：{t.hp}/{t.max_hp} HP"
            if t.master["id"] == "kuzuki":
                hp_info += f"（葛木 HP：{t.kuzuki_hp}/{t.kuzuki_max_hp}・{'親自迎戰中' if t.kuzuki_on_field else '後排待機'}）"
            msg = f"你發現 {t.name} 今晚在「{t.location}」（職階偏向：{t.servant_class}）！\n{hp_info}"
            if weather == "dry" or "hakuno_info" in st.ap_buffs:
                msg += f"\n💧 對方剩餘魔力：{t.mp}/{t.max_mp} MP。"
            if weather == "mud" or st.location in ("遠坂邸", "空中庭園"):
                msg += f"\n🏰 目標陣地：{'【已加固陣地】' if t.fortified else '【未加固】'}。"
            emit("private_msg", {"title": "🔭 夜間偵察", "body": msg})
    else:
        st.night_action = act
        if act == "fortify": st.fortified = True
        elif act == "dismantle": st.fortified = False
    if not check_win(code): sync_room(code); maybe_resolve_night(code)

@socketio.on("gather_intel")
def on_gather_intel(data):
    code, pid = data.get("code"), data.get("pid"); r = ROOMS.get(code); st = r["states"].get(pid) if r else None
    if not st or not st.alive or st.gathered_intel: return
    others = [s for s in r["states"].values() if s.alive and s.pid != pid and not s.revealed and (st.team is None or s.team != st.team)]
    st.gathered_intel = True
    weather = r.get("weather", "clear")
    mp_bonus = (10 if st.master["id"] == "tokiomi" else 0) + (5 if st.master["id"] == "waver" else 0) + (5 if st.has_mc("new_year") else 0) + (5 if weather == "dry" else 0)
    if mp_bonus > 0: st.mp = min(st.max_mp, st.mp + mp_bonus)
    mp_tag = f" [+{mp_bonus}MP]" if mp_bonus else ""
    if not others:
        alive_all = [s for s in r["states"].values() if s.alive] or [st]
        target = random.choice(alive_all)
        prompt = f"請講述關於從者「{target.true_name}」（職階：{target.servant_class}）的歷史／神話軼聞或 FGO 趣味小故事。"
        emit("private_msg", {"title": f"📖 梅林的閒談{mp_tag}", "body": ai_text(MERLIN_STORY_PROMPT, prompt, f"🌸 舞台假面都揭光了呢！來聊聊「{target.true_name}」的小插曲吧✨")}); sync_room(code); return
    t = random.choice(others)
    real_facts = f"真名：{t.true_name}\n職階：{t.servant_class}（{t.rarity}★）\n寶具：{t.np_name}（{t.np_target_type}）\n技能：{', '.join(t.skill_names) if t.skill_names else '無'}\n六維：筋力{t.str_rank} / 耐久{t.end_rank} / 敏捷{t.agi_rank} / 魔力{t.mana_rank} / 幸運{t.luck} / 寶具{t.np_rank}"
    ignore_fog = (st.master["id"] in ("elmelloi2", "soujuurou") or st.has_outer_realm)
    if weather == "fog" and not ignore_fog and random.random() < 0.50:
        riddle = "🌫️【濃霧干擾】\n" + ai_text(MERLIN_PROMPT, f"請根據以下設定給 1 條隱晦謎語：\n{real_facts}", f"🌸 霧中謎語：{t.rarity}★ 從者真名共 {len(t.true_name)} 字。")
    else:
        riddle = ai_text(MERLIN_PROMPT, f"請根據以下設定給 1 條具體謎語（嚴禁寫出真名與寶具全名）：\n{real_facts}", f"🌸 謎語線索：寶具類型為「{t.np_target_type}」，真名共 {len(t.true_name)} 字。")
    if st.master["id"] == "flat" and random.random() < 0.35:
        riddle += f"\n🃏【規則外天才】目標職階／星數：{t.rarity}★ {t.servant_class}"
    if st.has_clairvoyance: riddle += f"\n👁️【千里眼／妖精眼】目標剩餘魔力：{t.mp}/{t.max_mp} MP"
    st.intel_history.setdefault(t.pid, []).append(riddle)
    emit("private_msg", {"title": f"🕵️ 情報謎語（關於 {t.name}）{mp_tag}", "body": riddle}); sync_room(code)

@socketio.on("duel_move")
def on_duel_move(data):
    code, pid, did, move = data.get("code"), data.get("pid"), data.get("duel_id"), data.get("move")
    target_pid = data.get("target_pid"); r = ROOMS.get(code)
    if not r: return
    weather = r.get("weather", "clear")
    d = next((x for x in r["duels"] if x["id"] == did and not x["resolved"]), None)
    if not d or pid not in d["pids"]: return
    st = r["states"][pid]
    if st.madness_locked_this_turn and move in ("counter", "flee"): return emit("error_msg", {"msg": "【狂氣失控】本回合無法選擇反擊與逃跑！"})
    if d.get("sudden_death") and move == "np": return emit("error_msg", {"msg": "突襲戰禁止使用寶具！"})
    if move == "np" and not (st.master["id"] == "kuzuki" and st.kuzuki_on_field):
        if st.has_kings_contempt and not _kings_contempt_unlocked(r, st): return emit("error_msg", {"msg": "【王之蔑視】尚未解封！"})
        if st.np_sealed_turns > 0: return emit("error_msg", {"msg": "寶具封印中！"})
    if move == "np" and st.mp < st.np_cost(weather): return emit("error_msg", {"msg": "魔力不足！"})
    d["choices"][pid] = move
    if target_pid: d.setdefault("targets", {})[pid] = target_pid
    maybe_resolve_duels(code)

@socketio.on("identify")
def on_identify(data):
    code, pid, target_pid, guess = data.get("code"), data.get("pid"), data.get("target_pid"), (data.get("guess") or "").strip(); r = ROOMS.get(code)
    if not r or not guess: return
    caller, victim = r["states"].get(pid), r["states"].get(target_pid)
    if not caller or not victim or not caller.alive or not victim.alive or victim.revealed: return
    alias_map = {"阿爾托莉雅": ["亞瑟", "呆毛", "藍傻", "saber", "騎士王", "亞瑟王"], "吉爾伽美什": ["金閃閃", "閃閃", "英雄王", "gil"], "衛宮": ["紅a", "士郎", "弓兵", "衛宮士郎"], "庫・丘林": ["大狗", "庫夫林", "槍哥"], "赫拉克勒斯": ["b叔", "海格力斯", "大英雄"], "伊斯坎達爾": ["征服王", "大帝", "亞歷山大"], "山之翁": ["初代", "王哈", "王哈桑", "哈桑"], "梅林": ["花之魔術師", "舊梅", "偽冠位"], "斯卡哈": ["師匠", "影之國女王"], "莫德雷德": ["小莫", "莫仔"], "蘭斯洛特": ["長江", "蘭斯"], "艾梅洛閣下II": ["韋伯", "王妃", "二世"]}
    g, tn, npn = normalize_text(guess), normalize_text(victim.true_name), normalize_text(victim.np_name)
    alias_hit = any(any(normalize_text(a) in g or g in normalize_text(a) for a in aliases) for canon, aliases in alias_map.items() if normalize_text(canon) in tn or tn in normalize_text(canon))
    ok = alias_hit or (len(g) >= 2 and (g in tn or tn in g or (npn != "固有寶具" and (g in npn or npn in g)))) or difflib.SequenceMatcher(None, g, tn).ratio() >= 0.45 or (npn != "固有寶具" and difflib.SequenceMatcher(None, g, npn).ratio() >= 0.45)
    if ok:
        victim.revealed = True; caller.reveals_done += 1
        dmg = 30 if caller.master["id"] in ("kirei", "elmelloi2", "tokiomi") else 20
        if victim.has_faith_prot: dmg = max(1, dmg - 8)
        if victim.master["id"] == "amakusa": dmg = max(1, dmg // 2)
        victim.hp = max(0, victim.hp - dmg); caller.dmg_dealt += dmg
        room_broadcast(code, "sfx", {"kind": "reveal"})
        add_log(code, f"🔍 真名看破成功！{caller.name} 識破 {victim.name} 為 {victim.servant_class}・{victim.true_name}（-{dmg} HP）！", "win")
        if victim.hp <= 0: victim.alive = False; r["elim_order"].append(victim.pid)
    else:
        base_pen = 7 if caller.master["id"] == "kiritsugu" else (8 if (caller.master["id"] == "sisigou" and caller.is_duel_mode) else (10 if caller.master["id"] in ("elmelloi2", "kirei") else 15))
        pen = max(1, base_pen + (5 if victim.has_innocent_monster else 0) - (5 if caller.has_mc("new_year") else 0))
        caller.hp = max(0, caller.hp - pen)
        add_log(code, f"❌ {caller.name} 真名看破猜錯，反噬 -{pen} HP！", "combat")
        if caller.hp <= 0: caller.alive = False; r["elim_order"].append(caller.pid)
    if not check_win(code): sync_room(code)

@socketio.on("use_seal")
def on_use_seal(data):
    code, pid, stype = data.get("code"), data.get("pid"), data.get("seal_type"); r = ROOMS.get(code); st = r["states"].get(pid) if r else None
    if not st or not st.alive or st.command_seals <= 0: return
    st.command_seals -= 1
    if stype == "heal": st.hp = min(st.max_hp, st.hp + 40); msg = "回復 +40 HP"
    elif stype == "buff": st.np_buff = True; msg = "本回合傷害翻倍"
    else: st.escaped = True; msg = "本回合遭遇戰必逃成功"
    emit("private_msg", {"title": "🩸 令咒已發動", "body": f"{msg}（剩餘令咒：{st.command_seals}）"}); sync_room(code)

@socketio.on("cast_master")
def on_cast_master(data):
    code, pid = data.get("code"), data.get("pid"); r = ROOMS.get(code); st = r["states"].get(pid) if r else None
    if not st or not st.alive or r["phase"] != "day": return
    if st.master_cd > 0 or st.master_active: return emit("error_msg", {"msg": "御主魔術冷卻中，或本回合已發動過！"})
    m = st.master; st.master_active = True; st.master_cd = max(1, m["cd"] - (1 if st.has_mc("atlas") else 0)); extra = ""
    if m["id"] == "illya":
        if st.mp < 10: st.master_active = False; st.master_cd = 0; return emit("error_msg", {"msg": "魔力不足 10 MP！"})
        st.mp -= 10; extra = "\n→ 已消耗 10 MP，減傷 25% 並封印對手寶具 1 回合！"
    elif m["id"] == "irisviel":
        if st.mp < 15: st.master_active = False; st.master_cd = 0; return emit("error_msg", {"msg": "魔力不足 15 MP！"})
        st.mp -= 15; st.hp = min(st.max_hp, st.hp + 22); extra = "\n→ 已消耗 15 MP，回復 +22 HP 並獲得本回合減傷 20%！"
    elif m["id"] == "kuzuki":
        st.kuzuki_on_field = not st.kuzuki_on_field
        st.kuzuki_switched_this_turn = True
        st.master_cd = 1
        if st.kuzuki_on_field:
            extra = f"\n→ 葛木宗一郎親自踏上戰線！（葛木 HP：{st.kuzuki_hp}/{st.kuzuki_max_hp}）\n   本回合改用絕技【無拍子・蛇之擊】"
        else:
            extra = "\n→ 戰線交還給從者，葛木退居幕後（本回合不觸發後排回血）。"
    elif m["id"] == "ayaka_sf":
        st.hp = min(st.max_hp, st.hp + 10); st.mp = min(st.max_mp, st.mp + 8)
        extra = "\n→ 回復 +10 HP / +8 MP，本回合減傷 25%（受擊則下回合普攻 +12%）！"
    elif m["id"] == "kariya": st.hp, st.mp = max(1, st.hp - 12), min(st.max_mp, st.mp + 25); extra = "\n→ 自損 12 HP，獲 +25 MP"
    elif m["id"] == "ritsuka": st.mp = min(st.max_mp, st.mp + 15); extra = "\n→ 攻擊 +25% 並回 +15 MP"
    elif m["id"] == "gil_master": st.mp = min(st.max_mp, st.mp + 8); extra = "\n→ 已回復 +8 MP，本回合獲得「全知先讀」！"
    elif m["id"] == "elmelloi2":
        st.mp = min(st.max_mp, st.mp + 15); others = [s for s in r["states"].values() if s.alive and s.pid != pid and (st.team is None or s.team != st.team)]
        if others: t = random.choice(others); extra = f"\n→ +15 MP\n🔎 解析：{t.name}（{t.rarity}★ {t.servant_class}）"
    quote = MASTER_SKILL_QUOTES.get(m["name"], m["active_name"])
    room_broadcast(code, "master_banner", {"name": f"{st.name}（{m['name']}）", "quote": quote})
    emit("private_msg", {"title": f"🪄 發動御主魔術【{m['active_name']}】", "body": f"{m['active_desc']}{extra}"}); sync_room(code)

@socketio.on("propose_ally")
def on_propose_ally(data):
    code, pid, tid = data.get("code"), data.get("pid"), data.get("target_pid")
    r = ROOMS.get(code)
    if not r or r["phase"] != "day" or pid == tid: return
    a, b = r["states"].get(pid), r["states"].get(tid)
    if not a or not b or not a.alive or not b.alive: return
    if _are_allied(r, pid, tid): return emit("error_msg", {"msg": "你們已經是同盟關係了！"})
    if b.is_ai:
        if random.random() < 0.55:
            r.setdefault("alliances", []).append({"pids": [pid, tid], "until_round": r["round_num"] + 2})
            add_log(code, f"🤝 {a.name} 與 {b.name} 締結了臨時同盟（持續 2 回合）！", "info"); sync_room(code)
        else: emit("private_msg", {"title": "同盟遭拒", "body": f"{b.name} 拒絕了你的同盟提議。"})
    elif b.sid:
        socketio.emit("ally_invite", {"from_pid": pid, "from_name": a.name}, to=b.sid)
        emit("private_msg", {"title": "已送出邀請", "body": f"已向 {b.name} 送出臨時同盟邀請！"})

@socketio.on("respond_ally")
def on_respond_ally(data):
    code, pid, from_pid, accept = data.get("code"), data.get("pid"), data.get("from_pid"), bool(data.get("accept"))
    r = ROOMS.get(code)
    if not r or not accept: return
    a, b = r["states"].get(from_pid), r["states"].get(pid)
    if a and b and a.alive and b.alive and not _are_allied(r, from_pid, pid):
        r.setdefault("alliances", []).append({"pids": [from_pid, pid], "until_round": r["round_num"] + 2})
        add_log(code, f"🤝 {a.name} 與 {b.name} 締結了臨時同盟（持續 2 回合）！", "info"); sync_room(code)

@socketio.on("betray_ally")
def on_betray_ally(data):
    code, pid, tid = data.get("code"), data.get("pid"), data.get("target_pid")
    r = ROOMS.get(code)
    if not r: return
    a, b = r["states"].get(pid), r["states"].get(tid)
    if not a or not b or not _are_allied(r, pid, tid): return
    r["alliances"] = [al for al in r["alliances"] if set(al["pids"]) != {pid, tid}]
    r.setdefault("betrayers", set()).add(pid)
    b.hp = max(1, b.hp - 20); a.dmg_dealt += 20; r["bounty_pid"] = pid
    add_log(code, f"🗡️【背叛！】{a.name} 撕毀了與 {b.name} 的同盟，突襲造成 20 固定傷！{a.name} 被掛上獵殺令！", "death"); sync_room(code)

@socketio.on("anon_broadcast")
def on_anon_broadcast(data):
    code, pid = data.get("code"), data.get("pid")
    text = (data.get("text") or "").strip()[:80]
    r = ROOMS.get(code)
    if not r or r["phase"] != "day" or not text: return
    st = r["states"].get(pid)
    if not st or not st.alive: return
    if pid in r.get("anon_used", set()): return emit("error_msg", {"msg": "本回合已經發送過匿名廣播了！"})
    if st.mp < 10: return emit("error_msg", {"msg": "魔力不足 10 MP！"})
    st.mp -= 10; r.setdefault("anon_used", set()).add(pid)
    add_log(code, f"🎭【匿名傳訊】「{text}」", "phase"); sync_room(code)

@socketio.on("chat_msg")
def on_chat_msg(data):
    code, pid = (data.get("code") or "").strip().upper(), data.get("pid")
    text = (data.get("text") or "").strip()[:120]; r = ROOMS.get(code)
    if not r or not text: return
    m = next((x for x in r["members"] if x["pid"] == pid), None)
    if not m: return
    msg = {"name": m["name"], "title": m.get("title", ""), "text": text, "is_host": (pid == r["host_pid"])}
    r.setdefault("chats", []).append(msg)
    if len(r["chats"]) > 60: r["chats"] = r["chats"][-60:]
    room_broadcast(code, "chat_msg", msg)

@socketio.on("disband_room")
def on_disband_room(data):
    code, pid = (data.get("code") or "").strip().upper(), data.get("pid"); r = ROOMS.get(code)
    if not r or pid != r["host_pid"]: return emit("error_msg", {"msg": "只有房主可以解散房間！"})
    room_broadcast(code, "room_disbanded", {"msg": f"房主 {r['host_name']} 已解散房間（{code}）。"})
    for m in r["members"]:
        if m["sid"]: SID_TO_ROOM.pop(m["sid"], None)
    ROOMS.pop(code, None); emit_lobby_list()

@socketio.on("leave_room_req")
def on_leave_room_req(data):
    code, pid = (data.get("code") or "").strip().upper(), data.get("pid"); r = ROOMS.get(code)
    if not r or r["phase"] != "lobby": return
    if pid == r["host_pid"]: on_disband_room({"code": code, "pid": pid}); return
    r["members"] = [m for m in r["members"] if m["pid"] != pid]
    SID_TO_ROOM.pop(request.sid, None); leave_room(code); emit_lobby_list(); sync_room(code)

@socketio.on("disconnect")
def on_disconnect():
    info = SID_TO_ROOM.pop(request.sid, None)
    if not info: return
    code, pid = info
    r = ROOMS.get(code)
    if not r: return
    for m in r["members"]:
        if m["pid"] == pid:
            m["sid"] = None
    if r.get("host_pid") == pid:
        next_host = next((m for m in r["members"] if not m["is_ai"] and m["sid"]), None)
        if next_host:
            r["host_pid"] = next_host["pid"]
            r["host_name"] = next_host["name"]
            add_log(code, f"👑 房主離線，已自動將房主移交給 {next_host['name']}。", "info")
            sync_room(code)
            emit_lobby_list()

if __name__ == "__main__":
    socketio.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
