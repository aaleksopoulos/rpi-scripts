from dotenv import load_dotenv
import os, logging, asyncio, json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes
from wakeonlan import send_magic_packet

load_dotenv()

API_TOKEN = os.getenv("API_TOKEN")
USER_ID = os.getenv("USER_ID")
PC_MAC = os.getenv("PC_MAC")
# Το HTTP API του xmas_tree.py (δες xmas_tree/README.md)
XMAS_URL = os.getenv("XMAS_URL", "http://127.0.0.1:8765").rstrip("/")

# Ρύθμιση Logging για να βλέπεις σφάλματα
logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
# Το httpx γράφει κάθε URL στο log σε INFO, και τα URL περιέχουν το API_TOKEN
logging.getLogger("httpx").setLevel(logging.WARNING)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Γεια! Στείλε /wake για να ανοίξω το PC ή /tree για το δέντρο.")

async def wake(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    print("user_id", user_id)
   
    if user_id == int(USER_ID):
        # Εδώ βάζεις τη MAC Address του PC σου
        send_magic_packet(PC_MAC)
        await update.message.reply_text("🚀 Το Magic Packet στάλθηκε!")
    else:
        await update.message.reply_text("🚫 Μη εξουσιοδοτημένος χρήστης.")

TREE_HELP = (
    "/tree — κατάσταση\n"
    "/tree MODE [ένταση] [δευτ.] — π.χ. /tree aurora 0.2 ή /tree classic,candle - 60\n"
    "/tree off — σβήσιμο\n"
    "/tree auto — πίσω στο ωράριο"
)

def xmas_request(path, params=None):
    """Κλήση στο HTTP API του δέντρου: με params γίνεται POST, χωρίς params GET."""
    data = urlencode(params).encode() if params is not None else None
    with urlopen(Request(XMAS_URL + path, data=data), timeout=5) as resp:
        return json.load(resp)

def describe_tree(status):
    profile = status["profile"]
    if profile is None:
        text = "🌑 Το δέντρο είναι σβηστό."
    else:
        brightness = profile["brightness"] or "του κάθε εφέ"
        text = f"🎄 {', '.join(profile['modes'])} (ένταση {brightness}"
        if len(profile["modes"]) > 1:
            text += f", αλλαγή ανά {profile['interval']} δευτ."
        text += ")"
    schedule = status.get("schedule")
    if schedule:
        text += f"\n⏰ Ωράριο {schedule['on']}–{schedule['off']}"
    return text

async def tree(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    if update.effective_user.id != int(USER_ID):
        await message.reply_text("🚫 Μη εξουσιοδοτημένος χρήστης.")
        return

    args = context.args
    if not args or args[0] == "status":
        path, params = "/status", None
    elif args[0] == "help":
        await message.reply_text(TREE_HELP)
        return
    elif args[0] in ("off", "auto"):
        path, params = "/" + args[0], {}
    else:
        path, params = "/set", {"mode": args[0]}
        if len(args) > 1 and args[1] != "-":
            params["brightness"] = args[1]
        if len(args) > 2:
            params["interval"] = args[2]

    try:
        # Το urllib μπλοκάρει, οπότε τρέχει σε thread για να μην παγώνει το bot
        status = await asyncio.to_thread(xmas_request, path, params)
    except HTTPError as e:  # π.χ. άγνωστο mode: το μήνυμα λέει τα διαθέσιμα
        try:
            error = json.load(e)["error"]
        except (ValueError, KeyError):
            error = str(e)
        await message.reply_text(f"⚠️ {error}")
        return
    except (URLError, OSError) as e:
        logging.warning("Το δέντρο δεν απαντά στο %s: %s", XMAS_URL, e)
        await message.reply_text("⚠️ Το δέντρο δεν απαντά. Τρέχει το xmas service;")
        return
    await message.reply_text(describe_tree(status))

if __name__ == '__main__':
    application = ApplicationBuilder().token(API_TOKEN).build()

    # Handlers για τις εντολές
    application.add_handler(CommandHandler('start', start))
    application.add_handler(CommandHandler('wake', wake))
    application.add_handler(CommandHandler('tree', tree))

    application.run_polling()
