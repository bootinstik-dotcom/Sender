import asyncio
import json
import os
import random
import re
import time

from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message
import zipfile
from telethon import TelegramClient
from telethon.errors import (
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    SessionPasswordNeededError,
    UserNotParticipantError,
)

load_dotenv()

BOT_TOKEN = os.environ["BOT_TOKEN"]
API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
ADMIN_IDS = {int(x) for x in os.environ["ADMIN_IDS"].split(",") if x.strip()}
CONFIG_FILE = "config.json"

os.makedirs("sessions", exist_ok=True)
os.makedirs("banners", exist_ok=True)

# ---------- ظاهر دکمه‌ها ----------
# شناسه ایموجی پریمیوم هر دکمه اینجا قرار می‌گیرد، مثلاً "run": "5368324170671202286"
ICONS = {
    "stop": "5359543311897998264",
    "status": "5231200819986047254",
    "list": "5424818078833715060",
    "acc_add": "5406745015365943482",
    "add": "5397916757333654639",
    "interval": "5386367538735104399",
    "delete": "5445267414562389170",
    "cancel": "5210952531676504517",
    "menu": "5282843764451195532",
}

# شناسه ایموجی‌های وضعیت (برای نمایش در متن پیام‌ها)
TEXT_ICONS = {
    "ok": "5206607081334906820",
    "error": "5447644880824181073",
    "on": "5416081784641168838",
    "off": "5411225014148014586",
    "code": "5253742260054409879",
    "password": "5224607267797606837",
}

DEFAULT_EMOJI = {
    "run": "▶️", "stop": "⏹", "status": "📊", "list": "📋", "acc_add": "👤",
    "add": "➕", "interval": "⏱", "delete": "🗑", "cancel": "❌", "menu": "🏠",
    "check": "🔎",
}

# رنگ دکمه: success = سبز، danger = قرمز، primary = آبی
STYLE = {
    "run": "success", "add": "success",
    "stop": "danger", "delete": "danger", "cancel": "danger",
}


def btn(key, text, data):
    style = STYLE.get(key, "primary")
    icon = ICONS.get(key)
    if icon:
        return InlineKeyboardButton(text=text, callback_data=data, style=style, icon_custom_emoji_id=icon)
    return InlineKeyboardButton(text=f"{DEFAULT_EMOJI[key]} {text}", callback_data=data, style=style)


def load_cfg():
    with open(CONFIG_FILE, encoding="utf-8") as f:
        return json.load(f)


def save_cfg(cfg):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


cfg = load_cfg()
clients = {}
pending = {}
running = False
loop_task = None


class AddAccount(StatesGroup):
    name = State()
    phone = State()
    code = State()
    password = State()


class AddCampaign(StatesGroup):
    group = State()
    banner = State()
    caption = State()


class SetInterval(StatesGroup):
    value = State()


# ---------- کیبوردها ----------

def main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [btn("run", "شروع تبلیغ", "run"), btn("stop", "توقف", "stop")],
        [btn("status", "وضعیت", "status"), btn("list", "تبلیغ‌ها", "list")],
        [btn("acc_add", "افزودن اکانت", "acc_add"), btn("add", "افزودن تبلیغ", "add")],
        [btn("interval", "تغییر فاصله", "interval"), btn("check", "بررسی عضویت", "check")],
    ])


def cancel_kb():
    return InlineKeyboardMarkup(inline_keyboard=[[btn("cancel", "انصراف", "cancel")]])


def banner_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏭ بدون بنر", callback_data="skip_banner", style="primary")],
        [btn("cancel", "انصراف", "cancel")],
    ])


# ---------- ارسال با تلتون ----------

async def get_client(name):
    if name not in clients:
        c = TelegramClient(f"sessions/{name}", API_ID, API_HASH)
        await c.connect()
        if not await c.is_user_authorized():
            raise RuntimeError(f"اکانت {name} وارد نشده است")
        clients[name] = c
    return clients[name]


async def notify_admins(text):
    for admin in ADMIN_IDS:
        try:
            await bot.send_message(admin, text)
        except Exception as ex:
            print("notify failed:", ex)


async def campaign_loop():
    global running
    await notify_admins(f"▶️ تبلیغ شروع شد ({len(cfg['campaigns'])} مورد)")
    while running:
        for camp in list(cfg["campaigns"]):
            if not running:
                break
            try:
                client = await get_client(camp["account"])
                if camp.get("banner"):
                    await client.send_file(camp["group"], camp["banner"], caption=camp["caption"])
                else:
                    await client.send_message(camp["group"], camp["caption"])
                print("sent:", camp["group"])
            except FloodWaitError as e:
                print("flood wait", e.seconds)
                await notify_admins(f"⏳ محدودیت تلگرام | اکانت: {camp['account']} | حدود {e.seconds} ثانیه صبر")
                await asyncio.sleep(e.seconds)
            except Exception as ex:
                print("error in", camp["group"], ex)
                await notify_admins(
                    f"⚠️ خطا | اکانت: {camp['account']} | گروه: {camp['group']}\n"
                    f"{type(ex).__name__}: {ex}"
                )
            await asyncio.sleep(random.randint(cfg["min_gap"], cfg["max_gap"]))
        for _ in range(cfg["interval_minutes"] * 6):
            if not running:
                break
            await asyncio.sleep(10)
    await notify_admins("⏹ تبلیغ متوقف شد")


def next_account_name():
    n = 1
    while os.path.exists(f"sessions/Acc_{n}.session"):
        n += 1
    return f"Acc_{n}"


def show_name(name):
    return name.replace("_", " ")


def normalize_group(text):
    text = (text or "").strip()
    m = re.fullmatch(r"(?:https?://)?t\.me/([A-Za-z0-9_]{5,})/?", text)
    if m:
        return "@" + m.group(1)
    if re.fullmatch(r"@[A-Za-z0-9_]{5,}", text):
        return text
    return None


async def drop_pending(user_id):
    p = pending.pop(user_id, None)
    if p:
        try:
            await p["client"].disconnect()
        except Exception:
            pass


# ---------- بات ----------

bot = Bot(BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())
dp.message.filter(F.from_user.id.in_(ADMIN_IDS))
dp.callback_query.filter(F.from_user.id.in_(ADMIN_IDS))


def has_custom_emoji(m: Message):
    return any(e.type == "custom_emoji" for e in (m.entities or []))


# ابزار شناسه ایموجی: ادمین هر پیام با ایموجی پریمیوم بفرستد، شناسه‌اش برگردانده می‌شود
@dp.message(has_custom_emoji)
async def detect_emoji(m: Message):
    raw = (m.text or "").encode("utf-16-le")
    lines = []
    for e in m.entities:
        if e.type == "custom_emoji":
            char = raw[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le", errors="ignore")
            lines.append(f"{char}  →  {e.custom_emoji_id}")
    await m.answer("\n".join(lines))


@dp.message(CommandStart())
async def cmd_start(m: Message, state: FSMContext):
    await drop_pending(m.from_user.id)
    await state.clear()
    await m.answer("🏠 منوی اصلی", reply_markup=main_menu())


@dp.callback_query(F.data == "menu")
async def cb_menu(cb: CallbackQuery, state: FSMContext):
    await drop_pending(cb.from_user.id)
    await state.clear()
    await cb.answer()
    await cb.message.answer("🏠 منوی اصلی", reply_markup=main_menu())


@dp.callback_query(F.data == "cancel")
async def cb_cancel(cb: CallbackQuery, state: FSMContext):
    await drop_pending(cb.from_user.id)
    await state.clear()
    await cb.answer("لغو شد")
    await cb.message.answer("🏠 منوی اصلی", reply_markup=main_menu())


@dp.callback_query(F.data == "run")
async def cb_run(cb: CallbackQuery):
    global running, loop_task
    if running:
        return await cb.answer("تبلیغ از قبل در حال اجراست", show_alert=True)
    if not cfg["campaigns"]:
        return await cb.answer("هنوز تبلیغی ثبت نشده", show_alert=True)
    running = True
    loop_task = asyncio.create_task(campaign_loop())
    await cb.answer("تبلیغ شروع شد")
    await cb.message.answer("▶️ تبلیغ شروع شد", reply_markup=main_menu())


@dp.callback_query(F.data == "stop")
async def cb_stop(cb: CallbackQuery):
    global running
    running = False
    await cb.answer()
    await cb.message.answer("⏹ بعد از ارسال فعلی متوقف می‌شود", reply_markup=main_menu())


@dp.callback_query(F.data == "status")
async def cb_status(cb: CallbackQuery):
    text = (
        f"وضعیت: {'🟢 فعال' if running else '🔴 متوقف'}\n"
        f"تعداد تبلیغ‌ها: {len(cfg['campaigns'])}\n"
        f"فاصله هر دور: {cfg['interval_minutes']} دقیقه"
    )
    await cb.answer()
    await cb.message.answer(text, reply_markup=main_menu())


def list_view():
    if not cfg["campaigns"]:
        return "هیچ تبلیغی ثبت نشده است.", main_menu()
    lines, rows = [], []
    for i, c in enumerate(cfg["campaigns"]):
        lines.append(f"{i + 1}. {c['group']} | اکانت: {show_name(c['account'])}")
        rows.append([btn("delete", f"حذف {i + 1}", f"del:{i}")])
    rows.append([btn("menu", "منوی اصلی", "menu")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


@dp.callback_query(F.data == "list")
async def cb_list(cb: CallbackQuery):
    text, kb = list_view()
    await cb.answer()
    await cb.message.answer(text, reply_markup=kb)


@dp.callback_query(F.data.startswith("del:"))
async def cb_delete(cb: CallbackQuery):
    idx = int(cb.data.split(":")[1])
    if idx >= len(cfg["campaigns"]):
        return await cb.answer("این تبلیغ وجود ندارد", show_alert=True)
    removed = cfg["campaigns"].pop(idx)
    save_cfg(cfg)
    await cb.answer("حذف شد")
    await cb.message.answer(f"🗑 تبلیغ «{removed['group']}» حذف شد")
    text, kb = list_view()
    await cb.message.answer(text, reply_markup=kb)


# ---- افزودن اکانت با شماره و کد ----

@dp.callback_query(F.data == "acc_add")
async def cb_acc_add(cb: CallbackQuery, state: FSMContext):
    await drop_pending(cb.from_user.id)
    name = next_account_name()
    await state.update_data(name=name)
    await state.set_state(AddAccount.phone)
    await cb.answer()
    await cb.message.answer(
        f"این اکانت «{show_name(name)}» ثبت می‌شود.\n"
        "شماره تلفن را با کد کشور بفرستید، مثلاً +989121234567:",
        reply_markup=cancel_kb(),
    )


@dp.message(AddAccount.name)
async def acc_name(m: Message, state: FSMContext):
    name = (m.text or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_]{2,32}", name):
        return await m.answer("فقط حروف انگلیسی، عدد و _ (حداقل ۲ حرف):", reply_markup=cancel_kb())
    if os.path.exists(f"sessions/{name}.session"):
        return await m.answer("این نام قبلاً استفاده شده؛ نام دیگری بفرستید:", reply_markup=cancel_kb())
    await state.update_data(name=name)
    await state.set_state(AddAccount.phone)
    await m.answer("شماره تلفن اکانت را با کد کشور بفرستید، مثلاً +989121234567:", reply_markup=cancel_kb())


@dp.message(AddAccount.phone)
async def acc_phone(m: Message, state: FSMContext):
    phone = re.sub(r"[\s\-()]", "", m.text or "")
    if not re.fullmatch(r"\+\d{8,15}", phone):
        return await m.answer("شماره معتبر نیست. مثل +989121234567 بفرستید:", reply_markup=cancel_kb())
    data = await state.get_data()
    await drop_pending(m.from_user.id)
    client = TelegramClient(f"sessions/{data['name']}", API_ID, API_HASH)
    try:
        await client.connect()
        sent = await client.send_code_request(phone)
    except FloodWaitError as e:
        await client.disconnect()
        await state.clear()
        return await m.answer(
            f"تلگرام موقتاً محدودیت گذاشته؛ حدود {e.seconds} ثانیه دیگر دوباره تلاش کنید.",
            reply_markup=main_menu(),
        )
    except Exception as ex:
        await client.disconnect()
        await state.clear()
        return await m.answer(f"ارسال کد انجام نشد: {ex}", reply_markup=main_menu())

    pending[m.from_user.id] = {
        "client": client,
        "phone": phone,
        "hash": sent.phone_code_hash,
        "name": data["name"],
    }
    await state.set_state(AddAccount.code)
    await m.answer(
        "کد تأیید به برنامه تلگرام همان اکانت فرستاده شد. کد را اینجا بفرستید:",
        reply_markup=cancel_kb(),
    )


async def finish_login(m: Message, state: FSMContext):
    p = pending.pop(m.from_user.id)
    me = await p["client"].get_me()
    await p["client"].disconnect()
    await state.clear()
    who = f"@{me.username}" if me.username else me.first_name
    await m.answer(f"✅ اکانت {show_name(p['name'])} ({who}) با موفقیت وارد شد", reply_markup=main_menu())


@dp.message(AddAccount.code)
async def acc_code(m: Message, state: FSMContext):
    uid = m.from_user.id
    p = pending.get(uid)
    if not p:
        await state.clear()
        return await m.answer("جلسه ورود منقضی شد؛ دوباره شروع کنید.", reply_markup=main_menu())
    code = re.sub(r"\D", "", m.text or "")
    if not code:
        return await m.answer("کد را فقط با عدد بفرستید:", reply_markup=cancel_kb())
    try:
        await p["client"].sign_in(phone=p["phone"], code=code, phone_code_hash=p["hash"])
    except SessionPasswordNeededError:
        await state.set_state(AddAccount.password)
        return await m.answer("این اکانت رمز دومرحله‌ای دارد. رمز را بفرستید:", reply_markup=cancel_kb())
    except PhoneCodeInvalidError:
        return await m.answer("کد اشتباه است، دوباره بفرستید:", reply_markup=cancel_kb())
    except PhoneCodeExpiredError:
        await drop_pending(uid)
        await state.clear()
        return await m.answer("کد منقضی شد. دوباره از دکمه افزودن اکانت شروع کنید.", reply_markup=main_menu())
    await finish_login(m, state)


@dp.message(AddAccount.password)
async def acc_password(m: Message, state: FSMContext):
    p = pending.get(m.from_user.id)
    if not p:
        await state.clear()
        return await m.answer("جلسه ورود منقضی شد؛ دوباره شروع کنید.", reply_markup=main_menu())
    try:
        await p["client"].sign_in(password=m.text or "")
    except PasswordHashInvalidError:
        return await m.answer("رمز اشتباه است، دوباره بفرستید:", reply_markup=cancel_kb())
    await finish_login(m, state)


# ---- تغییر فاصله ----

@dp.callback_query(F.data == "interval")
async def cb_interval(cb: CallbackQuery, state: FSMContext):
    await state.set_state(SetInterval.value)
    await cb.answer()
    await cb.message.answer(
        f"فاصله فعلی: {cfg['interval_minutes']} دقیقه\nعدد جدید را به دقیقه بفرستید:",
        reply_markup=cancel_kb(),
    )


@dp.message(SetInterval.value)
async def set_interval(m: Message, state: FSMContext):
    try:
        value = int((m.text or "").strip())
        if value <= 0:
            raise ValueError
    except ValueError:
        return await m.answer("لطفاً یک عدد مثبت بفرستید:", reply_markup=cancel_kb())
    cfg["interval_minutes"] = value
    save_cfg(cfg)
    await state.clear()
    await m.answer(f"✅ فاصله روی {value} دقیقه تنظیم شد", reply_markup=main_menu())


# ---- افزودن تبلیغ ----

@dp.callback_query(F.data == "add")
async def cb_add(cb: CallbackQuery):
    names = sorted(f[:-8] for f in os.listdir("sessions") if f.endswith(".session"))
    if not names:
        return await cb.answer("اول یک اکانت اضافه کنید (افزودن اکانت)", show_alert=True)
    rows = [[InlineKeyboardButton(text=f"👤 {show_name(n)}", callback_data=f"acc:{n}", style="primary")] for n in names]
    rows.append([btn("cancel", "انصراف", "cancel")])
    await cb.answer()
    await cb.message.answer("اکانت این تبلیغ را انتخاب کنید:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@dp.callback_query(F.data.startswith("acc:"))
async def cb_pick_account(cb: CallbackQuery, state: FSMContext):
    await state.update_data(account=cb.data[4:])
    await state.set_state(AddCampaign.group)
    await cb.answer()
    await cb.message.answer("آیدی گروه را بفرستید، مثلاً @mygroup", reply_markup=cancel_kb())


@dp.message(AddCampaign.group)
async def add_group(m: Message, state: FSMContext):
    group = normalize_group(m.text)
    if not group:
        return await m.answer(
            "آیدی یا لینک عمومی گروه را بفرستید، مثلاً @mygroup یا https://t.me/mygroup\n"
            "(لینک‌های دعوت خصوصی با +، پشتیبانی نمی‌شوند)",
            reply_markup=cancel_kb(),
        )
    await state.update_data(group=group)
    await state.set_state(AddCampaign.banner)
    await m.answer("بنر تبلیغ را به صورت عکس بفرستید، یا بدون بنر ادامه دهید:", reply_markup=banner_kb())


@dp.message(AddCampaign.banner, F.photo)
async def add_banner(m: Message, state: FSMContext, bot: Bot):
    photo = m.photo[-1]
    path = f"banners/{int(time.time())}_{photo.file_unique_id}.jpg"
    await bot.download(photo, destination=path)
    await state.update_data(banner=path)
    await state.set_state(AddCampaign.caption)
    await m.answer("متن تبلیغ را بفرستید:", reply_markup=cancel_kb())


@dp.callback_query(F.data == "skip_banner", AddCampaign.banner)
async def cb_skip_banner(cb: CallbackQuery, state: FSMContext):
    await state.update_data(banner=None)
    await state.set_state(AddCampaign.caption)
    await cb.answer()
    await cb.message.answer("متن تبلیغ را بفرستید:", reply_markup=cancel_kb())


@dp.message(AddCampaign.banner)
async def add_banner_wrong(m: Message):
    await m.answer("یک عکس بفرستید یا دکمه «بدون بنر» را بزنید:", reply_markup=banner_kb())


@dp.message(AddCampaign.caption)
async def add_caption(m: Message, state: FSMContext):
    caption = (m.text or "").strip()
    if not caption:
        return await m.answer("متن تبلیغ را به صورت متن بفرستید:", reply_markup=cancel_kb())
    data = await state.get_data()
    cfg["campaigns"].append({
        "account": data["account"],
        "group": data["group"],
        "banner": data.get("banner"),
        "caption": caption,
    })
    save_cfg(cfg)
    await state.clear()
    await m.answer(f"✅ تبلیغ برای {data['group']} اضافه شد", reply_markup=main_menu())


# ---- بررسی عضویت (فقط خواندنی) ----

async def check_membership():
    lines = []
    for camp in cfg["campaigns"]:
        try:
            client = await get_client(camp["account"])
            me = await client.get_me()
            await client.get_permissions(camp["group"], me)
            lines.append(f"✅ {camp['account']} در {camp['group']} عضو است")
        except UserNotParticipantError:
            lines.append(f"❌ {camp['account']} در {camp['group']} عضو نیست")
        except Exception as ex:
            lines.append(f"⚠️ {camp['account']} | {camp['group']}: {type(ex).__name__}")
    return lines


@dp.callback_query(F.data == "check")
async def cb_check(cb: CallbackQuery):
    if not cfg["campaigns"]:
        return await cb.answer("هنوز تبلیغی ثبت نشده", show_alert=True)
    await cb.answer()
    await cb.message.answer("🔎 در حال بررسی عضویت...")
    lines = await check_membership()
    missing = [l for l in lines if l.startswith("❌")]
    summary = f"نتیجه: {len(lines) - len(missing)} مورد عضو، {len(missing)} مورد نیست"
    await cb.message.answer("\n".join(lines) + "\n\n" + summary, reply_markup=main_menu())


# ---- بک‌آپ ----

@dp.message(Command("backup"))
async def cmd_backup(m: Message):
    path = f"backup_{time.strftime('%Y%m%d_%H%M%S')}.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(CONFIG_FILE)
        for root, _, files in os.walk("banners"):
            for f in files:
                if f != ".gitkeep":
                    z.write(os.path.join(root, f))
    try:
        await m.answer_document(FSInputFile(path), caption="📦 بک‌آپ تنظیمات و بنرها (بدون سشن)")
    finally:
        os.remove(path)


# ---- پیام‌های نامرتبط ----

@dp.message()
async def fallback(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("از دکمه‌های زیر استفاده کنید:", reply_markup=main_menu())


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
