import os
import logging
import sqlite3
import requests
from dotenv import load_dotenv
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
    KeyboardButton, ReplyKeyboardMarkup, ReplyKeyboardRemove,
    InputMediaPhoto
)
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, filters, ContextTypes, ConversationHandler
)
from telegram.error import BadRequest

# --- Настройка ---
load_dotenv()
logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

# --- Константы ---
# Состояния диалогов
(ADD_NAME, ADD_BRAND, ADD_CATEGORY, ADD_SUBCATEGORY, ADD_DESCRIPTION, ADD_PHOTO, ADD_VARIANTS) = range(7)
(EDIT_VARIANT_PRICE, EDIT_VARIANT_QUANTITY) = range(7, 9)
(ADD_NEW_VARIANT_SIZE, ADD_NEW_VARIANT_PRICE, ADD_NEW_VARIANT_QUANTITY) = range(9, 12)
(EDIT_PRODUCT_FIELD_VALUE,) = range(12, 13)
(QUICK_ADD_CATEGORY, QUICK_ADD_SUBCATEGORY, QUICK_ADD_LIST) = range(13, 16)
(EDIT_PRODUCT_PHOTO,) = range(16, 17)

# Определяем подкатегории
SUBCATEGORIES = {
    "кроссовки": ["Лайфстайл", "Бег", "Баскетбол", "Классика"],
    "одежда": ["Футболки", "Худи и свитшоты", "Шорты", "Штаны", "Аксессуары"]
}

# --- Переменные окружения ---
TOKEN = os.getenv('TELEGRAM_TOKEN')
IMGBB_API_KEY = os.getenv('IMGBB_API_KEY')
ADMINS = [int(x) for x in os.getenv('ADMINS', '').split(',') if x]
ADMIN_USERNAME = "@VibeeAdmin"


# --- База данных ---
def init_db():
    conn = sqlite3.connect('shop.db', check_same_thread=False)
    cur = conn.cursor()
    cur.execute('PRAGMA foreign_keys = ON;')
    cur.execute('''CREATE TABLE IF NOT EXISTS products (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, brand TEXT, 
        category TEXT, subcategory TEXT,
        description TEXT, image_url TEXT
    )''')
    cur.execute('''CREATE TABLE IF NOT EXISTS variants (
        id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL, size TEXT NOT NULL,
        price INTEGER NOT NULL, quantity INTEGER NOT NULL,
        FOREIGN KEY(product_id) REFERENCES products(id) ON DELETE CASCADE
    )''')
    cur.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY, chat_id INTEGER UNIQUE, username TEXT, is_admin BOOLEAN DEFAULT 0
    )''')
    cur.execute('''CREATE TABLE IF NOT EXISTS cart (
        user_id INTEGER, variant_id INTEGER, quantity INTEGER DEFAULT 1,
        PRIMARY KEY (user_id, variant_id),
        FOREIGN KEY(user_id) REFERENCES users(id), FOREIGN KEY(variant_id) REFERENCES variants(id) ON DELETE CASCADE
    )''')
    conn.commit()
    conn.close()


# --- Вспомогательные функции ---
def get_user(chat_id, username):
    conn = sqlite3.connect('shop.db', check_same_thread=False)
    cur = conn.cursor()
    cur.execute("SELECT id, is_admin FROM users WHERE chat_id = ?", (chat_id,))
    user = cur.fetchone()
    if not user:
        is_admin = 1 if chat_id in ADMINS else 0
        cur.execute("INSERT INTO users (chat_id, username, is_admin) VALUES (?, ?, ?)", (chat_id, username, is_admin))
        user_id = cur.lastrowid
        conn.commit()
    else:
        user_id, is_admin = user
    conn.close()
    return user_id, bool(is_admin)


def upload_to_imgbb(photo_file):
    if not IMGBB_API_KEY: return None
    url = "https://api.imgbb.com/1/upload"
    params = {"key": IMGBB_API_KEY}
    files = {"image": photo_file}
    try:
        response = requests.post(url, params=params, files=files, timeout=15)
        return response.json()["data"]["url"] if response.status_code == 200 else None
    except requests.RequestException as e:
        logger.error(f"Исключение при запросе к ImgBB: {e}")
        return None


async def delete_message(context: ContextTypes.DEFAULT_TYPE, chat_id: int, message_id: int):
    try:
        await context.bot.delete_message(chat_id, message_id)
    except BadRequest:
        logger.info(f"Не удалось удалить сообщение {message_id}, возможно, оно уже удалено.")


# --- Основные меню ---
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    get_user(update.effective_chat.id, update.effective_user.username)
    await show_main_menu(update, context, new_message=True)


# ИЗМЕНЕННАЯ ФУНКЦИЯ
async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE, new_message=False):
    chat_id = update.effective_chat.id
    _, is_admin = get_user(chat_id, update.effective_user.username)
    buttons = [
        [InlineKeyboardButton("Каталог 🛒", callback_data='catalog_menu')],
        [InlineKeyboardButton("Корзина 🛍️", callback_data='cart_view')]
    ]
    if is_admin:
        buttons.append([InlineKeyboardButton("👑 Админ-панель", callback_data='admin_panel')])
    reply_markup = InlineKeyboardMarkup(buttons)
    text = "Главное меню:"

    query = update.callback_query

    # Если это новое сообщение (от /start или после диалога)
    if new_message:
        if update.message:
            await update.message.reply_text(text, reply_markup=reply_markup)
        else:  # Вызвано из диалога без update.message
            await context.bot.send_message(chat_id=chat_id, text=text, reply_markup=reply_markup)
        return

    # Если это результат нажатия инлайн-кнопки
    if query:
        await query.answer()
        # НАДЕЖНЫЙ СПОСОБ: удалить старое сообщение и отправить новое.
        # Это работает независимо от того, было ли старое сообщение текстом или фото.
        await delete_message(context, query.message.chat_id, query.message.message_id)
        await context.bot.send_message(chat_id=query.message.chat_id, text=text, reply_markup=reply_markup)
    else:
        # Резервный вариант, если функция вызвана без query и new_message=False
        await context.bot.send_message(chat_id=chat_id, text=text, reply_markup=reply_markup)


# --- Каталог и товары ---
async def show_catalog(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    keyboard = [
        [InlineKeyboardButton("Кроссовки 👟", callback_data='category_кроссовки')],
        [InlineKeyboardButton("Одежда 👕", callback_data='category_одежда')],
        [InlineKeyboardButton("🔙 Назад в меню", callback_data='main_menu')]
    ]
    await query.edit_message_text("Выберите основную категорию:", reply_markup=InlineKeyboardMarkup(keyboard))


async def show_subcategories(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    category = query.data.split('_')[1]

    subcats = SUBCATEGORIES.get(category, [])
    keyboard = []
    for subcat in subcats:
        keyboard.append([InlineKeyboardButton(subcat, callback_data=f'subcat_{category}_{subcat}')])
    keyboard.append([
        InlineKeyboardButton("🔙 Назад", callback_data='catalog_menu'),
        InlineKeyboardButton("🏠 Главное меню", callback_data='main_menu')
    ])

    await query.edit_message_text(f"Выберите подкатегорию для '{category}':",
                                  reply_markup=InlineKeyboardMarkup(keyboard))


async def show_products(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    parts = query.data.split('_')
    category, subcategory = parts[1], parts[2]

    conn = sqlite3.connect('shop.db', check_same_thread=False)
    cur = conn.cursor()
    cur.execute("SELECT id, name FROM products WHERE category = ? AND subcategory = ? ORDER BY name ASC",
                (category, subcategory))
    products = cur.fetchall()
    conn.close()

    keyboard = []
    if products:
        for product_id, name in products:
            keyboard.append([InlineKeyboardButton(name, callback_data=f"product_{product_id}")])
    else:
        keyboard.append([InlineKeyboardButton("В этой подкатегории пока нет товаров", callback_data='noop')])
    keyboard.append([
        InlineKeyboardButton("🔙 Назад", callback_data=f'category_{category}'),
        InlineKeyboardButton("🏠 Главное меню", callback_data='main_menu')
    ])
    text = f"Товары в разделе '{subcategory}':"
    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(text=text, reply_markup=reply_markup)


async def show_product_detail(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    product_id = int(query.data.split('_')[1])

    conn = sqlite3.connect('shop.db', check_same_thread=False)
    cur = conn.cursor()
    cur.execute("SELECT * FROM products WHERE id = ?", (product_id,))
    product = cur.fetchone()
    if not product:
        await query.edit_message_text("Товар не найден.", reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔙 Назад", callback_data='catalog_menu')]]))
        return

    cur.execute("SELECT id, size, price, quantity FROM variants WHERE product_id = ?", (product_id,))
    variants = cur.fetchall()
    conn.close()

    caption_text = f"👟 *{product[1]}*\n\n*Бренд:* {product[2]}\n*Описание:* {product[5]}\n\n*Доступные размеры:*\n"
    keyboard = []
    has_available_variants = False
    for variant_id, size, price, quantity in variants:
        if quantity > 0:
            has_available_variants = True
            caption_text += f"• Размер: {size}, Цена: {price}₽ (осталось: {quantity} шт.)\n"
            keyboard.append(
                [InlineKeyboardButton(f"Добавить в корзину (размер {size})", callback_data=f"add_cart_{variant_id}")])

    if not has_available_variants: caption_text += "К сожалению, все размеры распроданы."

    keyboard.append([
        InlineKeyboardButton("🔙 Назад", callback_data=f'subcat_{product[3]}_{product[4]}'),
        InlineKeyboardButton("🏠 Главное меню", callback_data='main_menu')
    ])

    await delete_message(context, query.message.chat_id, query.message.message_id)
    if product[6]:
        await context.bot.send_photo(chat_id=query.message.chat_id, photo=product[6], caption=caption_text,
                                     parse_mode='Markdown', reply_markup=InlineKeyboardMarkup(keyboard))
    else:
        await context.bot.send_message(chat_id=query.message.chat_id, text=caption_text, parse_mode='Markdown',
                                       reply_markup=InlineKeyboardMarkup(keyboard))


# --- Корзина ---
async def add_to_cart(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    variant_id = int(query.data.split('_')[2])
    user_id, _ = get_user(update.effective_chat.id, update.effective_user.username)
    conn = sqlite3.connect('shop.db', check_same_thread=False)
    cur = conn.cursor()
    cur.execute("INSERT OR IGNORE INTO cart (user_id, variant_id, quantity) VALUES (?, ?, 0)", (user_id, variant_id))
    cur.execute("UPDATE cart SET quantity = quantity + 1 WHERE user_id = ? AND variant_id = ?", (user_id, variant_id))
    conn.commit()
    conn.close()
    await query.answer("✅ Товар добавлен в корзину!", show_alert=True)


async def show_cart(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id, _ = get_user(update.effective_chat.id, update.effective_user.username)
    conn = sqlite3.connect('shop.db', check_same_thread=False)
    cur = conn.cursor()
    cur.execute('''
        SELECT p.name, v.size, v.price, c.quantity
        FROM cart c
        JOIN variants v ON c.variant_id = v.id
        JOIN products p ON v.product_id = p.id
        WHERE c.user_id = ?
    ''', (user_id,))
    cart_items = cur.fetchall()
    conn.close()

    text = "🛒 *Ваша корзина:*\n\n"
    keyboard = []
    total_price = 0

    if not cart_items:
        text += "Ваша корзина пуста."
        keyboard.append([InlineKeyboardButton("🔙 Назад в меню", callback_data='main_menu')])
        await query.edit_message_text(text, parse_mode='Markdown', reply_markup=InlineKeyboardMarkup(keyboard))
        return

    for name, size, price, quantity in cart_items:
        item_total = price * quantity
        total_price += item_total
        text += f"*{name}* (размер {size}) - {quantity} шт. x {price}₽ = *{item_total}₽*\n"

    text += f"\n*Итого: {total_price}₽*\n\nДля оформления заказа свяжитесь с администратором: {ADMIN_USERNAME}"

    keyboard.append([InlineKeyboardButton("🗑️ Очистить корзину", callback_data='clear_cart')])
    keyboard.append([InlineKeyboardButton("🔙 Назад в меню", callback_data='main_menu')])

    await query.edit_message_text(text, parse_mode='Markdown', reply_markup=InlineKeyboardMarkup(keyboard))


async def clear_cart(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user_id, _ = get_user(update.effective_chat.id, update.effective_user.username)
    conn = sqlite3.connect('shop.db', check_same_thread=False)
    cur = conn.cursor()
    cur.execute("DELETE FROM cart WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()
    await query.answer("Корзина очищена", show_alert=True)
    await show_cart(update, context)


# --- Админ-панель ---
async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    keyboard = [
        [InlineKeyboardButton("➕ Добавить товар (подробно)", callback_data='add_product_start')],
        [InlineKeyboardButton("⚡️ Быстрое добавление", callback_data='quick_add_start')],
        [InlineKeyboardButton("📝 Список товаров", callback_data='list_products_0')],
        [InlineKeyboardButton("🔙 Назад в меню", callback_data='main_menu')]
    ]
    await query.edit_message_text("👑 Админ-панель", reply_markup=InlineKeyboardMarkup(keyboard))


async def list_products(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    page = int(query.data.split('_')[-1])
    offset = page * 5
    conn = sqlite3.connect('shop.db', check_same_thread=False)
    cur = conn.cursor()
    cur.execute("SELECT id, name FROM products ORDER BY name ASC LIMIT 5 OFFSET ?", (offset,))
    products = cur.fetchall()
    cur.execute("SELECT COUNT(*) FROM products")
    total_count = cur.fetchone()[0]
    conn.close()

    keyboard = []
    if products:
        for product_id, name in products:
            keyboard.append(
                [InlineKeyboardButton(f"{product_id}. {name}", callback_data=f"admin_view_{product_id}_{page}")])

    pagination_buttons = []
    if page > 0: pagination_buttons.append(InlineKeyboardButton("⬅️", callback_data=f'list_products_{page - 1}'))
    if offset + 5 < total_count: pagination_buttons.append(
        InlineKeyboardButton("➡️", callback_data=f'list_products_{page + 1}'))
    if pagination_buttons: keyboard.append(pagination_buttons)

    keyboard.append([
        InlineKeyboardButton("🔙 Назад", callback_data='admin_panel'),
        InlineKeyboardButton("🏠 Главное меню", callback_data='main_menu')
    ])
    await query.edit_message_text(f"Список товаров (страница {page + 1}):", reply_markup=InlineKeyboardMarkup(keyboard))


async def admin_view_product(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    parts = query.data.split('_')
    product_id, page = int(parts[2]), int(parts[3])

    conn = sqlite3.connect('shop.db', check_same_thread=False)
    cur = conn.cursor()
    cur.execute("SELECT name, brand, description, image_url FROM products WHERE id = ?", (product_id,))
    product = cur.fetchone()
    conn.close()

    if not product:
        await query.edit_message_text("Товар не найден.")
        return

    name, brand, description, image_url = product

    text = f"Управление товаром: *{name}*\n\n_ID: {product_id}, Бренд: {brand}_\n\nОписание: _{description}_"
    if image_url:
        text += f"\n\n[Текущее фото]({image_url})"
    else:
        text += "\n\nФотография не добавлена."

    keyboard = [
        [InlineKeyboardButton("✏️ Название", callback_data=f'admin_edit_field_name_{product_id}_{page}'),
         InlineKeyboardButton("✏️ Бренд", callback_data=f'admin_edit_field_brand_{product_id}_{page}')],
        [InlineKeyboardButton("✏️ Описание", callback_data=f'admin_edit_field_description_{product_id}_{page}'),
         InlineKeyboardButton("✏️ Фото", callback_data=f'admin_edit_photo_{product_id}_{page}')],
        [InlineKeyboardButton("📊 Управлять вариантами", callback_data=f'admin_manage_variants_{product_id}_{page}')],
        [InlineKeyboardButton("🗑️ Удалить товар", callback_data=f'admin_delete_confirm_{product_id}_{page}')],
        [
            InlineKeyboardButton(f"🔙 К списку", callback_data=f'list_products_{page}'),
            InlineKeyboardButton("🏠 Главное меню", callback_data='main_menu')
        ]
    ]
    await query.edit_message_text(text, parse_mode='Markdown', reply_markup=InlineKeyboardMarkup(keyboard),
                                  disable_web_page_preview=False)


async def admin_manage_variants(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    parts = query.data.split('_')
    product_id, page = int(parts[3]), int(parts[4])

    conn = sqlite3.connect('shop.db', check_same_thread=False)
    cur = conn.cursor()
    cur.execute("SELECT id, size, price, quantity FROM variants WHERE product_id = ?", (product_id,))
    variants = cur.fetchall()
    conn.close()

    text = "Управление вариантами товара.\nНажмите на '✏️' или '🗑️'."
    keyboard = []
    if variants:
        for variant_id, size, price, quantity in variants:
            variant_text = f"{size} - {price}₽ - {quantity} шт."
            keyboard.append([
                InlineKeyboardButton(variant_text, callback_data='noop'),
                InlineKeyboardButton("✏️", callback_data=f'admin_edit_variant_start_{variant_id}_{product_id}_{page}'),
                InlineKeyboardButton("🗑️",
                                     callback_data=f'admin_delete_variant_confirm_{variant_id}_{product_id}_{page}')
            ])

    keyboard.append([InlineKeyboardButton("➕ Добавить новый вариант",
                                          callback_data=f'admin_add_variant_start_{product_id}_{page}')])
    keyboard.append([
        InlineKeyboardButton("🔙 Назад к товару", callback_data=f'admin_view_{product_id}_{page}'),
        InlineKeyboardButton("🏠 Главное меню", callback_data='main_menu')
    ])

    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))


async def admin_delete_variant_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    parts = query.data.split('_')
    variant_id, product_id, page = int(parts[4]), int(parts[5]), int(parts[6])
    keyboard = [
        [InlineKeyboardButton("✅ ДА, УДАЛИТЬ ВАРИАНТ",
                              callback_data=f'admin_delete_variant_do_{variant_id}_{product_id}_{page}')],
        [InlineKeyboardButton("❌ НЕТ", callback_data=f'admin_manage_variants_{product_id}_{page}')]
    ]
    await query.edit_message_text("⚠️ Вы уверены, что хотите удалить этот ВАРИАНТ (размер)?",
                                  reply_markup=InlineKeyboardMarkup(keyboard))


async def admin_delete_variant_do(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    parts = query.data.split('_')
    variant_id, product_id, page = int(parts[4]), int(parts[5]), int(parts[6])

    conn = sqlite3.connect('shop.db', check_same_thread=False)
    cur = conn.cursor()
    cur.execute("DELETE FROM variants WHERE id = ?", (variant_id,))
    conn.commit()
    conn.close()

    await query.answer("Вариант удален.", show_alert=True)
    query.data = f'admin_manage_variants_{product_id}_{page}'
    await admin_manage_variants(update, context)


async def admin_confirm_delete(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    parts = query.data.split('_')
    product_id, page = int(parts[3]), int(parts[4])
    keyboard = [
        [InlineKeyboardButton("✅ ДА, УДАЛИТЬ ВЕСЬ ТОВАР", callback_data=f'admin_delete_do_{product_id}_{page}')],
        [InlineKeyboardButton("❌ НЕТ", callback_data=f'admin_view_{product_id}_{page}')]
    ]
    await query.edit_message_text("⚠️ Вы уверены, что хотите удалить этот ТОВАР и все его варианты?",
                                  reply_markup=InlineKeyboardMarkup(keyboard))


async def admin_delete_product(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    parts = query.data.split('_')
    product_id, page = int(parts[3]), int(parts[4])
    conn = sqlite3.connect('shop.db', check_same_thread=False)
    cur = conn.cursor()
    cur.execute("DELETE FROM products WHERE id = ?", (product_id,))
    conn.commit()
    conn.close()

    await query.answer("Товар удален.", show_alert=True)
    query.data = f'list_products_{page}'
    await list_products(update, context)


# --- Диалоги ---
# Диалог быстрого добавления
async def quick_add_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data['quick_add'] = {}
    await query.edit_message_text(text="⚡️ Переход в режим быстрого добавления...")
    keyboard = [[KeyboardButton(cat.capitalize())] for cat in SUBCATEGORIES.keys()]
    await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text="Выберите основную КАТЕГОРИЮ для всех товаров.\nДля отмены в любой момент введите /cancel.",
        reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True, one_time_keyboard=True)
    )
    return QUICK_ADD_CATEGORY


async def quick_add_category(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    category = update.message.text.lower()
    if category not in SUBCATEGORIES:
        await update.message.reply_text("Пожалуйста, выберите категорию с помощью кнопок.")
        return QUICK_ADD_CATEGORY
    context.user_data['quick_add']['category'] = category
    subcats = SUBCATEGORIES[category]
    keyboard = [[KeyboardButton(s)] for s in subcats]
    await update.message.reply_text(
        "Отлично. Теперь выберите ПОДКАТЕГОРИЮ.",
        reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True, one_time_keyboard=True)
    )
    return QUICK_ADD_SUBCATEGORY


async def quick_add_subcategory(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    subcategory = update.message.text
    category = context.user_data['quick_add']['category']
    if subcategory not in SUBCATEGORIES.get(category, []):
        await update.message.reply_text("Пожалуйста, выберите подкатегорию с помощью кнопок.")
        return QUICK_ADD_SUBCATEGORY
    context.user_data['quick_add']['subcategory'] = subcategory
    await update.message.reply_text(
        "Принято. Теперь отправьте список товаров.\n\n"
        "Каждый товар с новой строки в формате:\n`Название товара - Бренд`",
        reply_markup=ReplyKeyboardRemove(), parse_mode='Markdown'
    )
    return QUICK_ADD_LIST


async def quick_add_list_receive(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    lines = update.message.text.strip().split('\n')
    added_count = 0
    skipped_lines = []
    category = context.user_data['quick_add']['category']
    subcategory = context.user_data['quick_add']['subcategory']
    conn = sqlite3.connect('shop.db', check_same_thread=False)
    cur = conn.cursor()
    for line in lines:
        if ' - ' in line:
            parts = line.split(' - ', 1)
            name, brand = parts[0].strip(), parts[1].strip()
            cur.execute(
                'INSERT INTO products (name, brand, category, subcategory, description, image_url) VALUES (?, ?, ?, ?, ?, ?)',
                (name, brand, category, subcategory, "Описание не добавлено", None)
            )
            added_count += 1
        else:
            skipped_lines.append(line)
    conn.commit()
    conn.close()
    response_text = f"✅ Успешно добавлено товаров: {added_count}."
    if skipped_lines:
        response_text += "\n\n⚠️ Следующие строки были пропущены (неверный формат):\n" + "\n".join(
            [f"- `{line}`" for line in skipped_lines]
        )
    await update.message.reply_text(response_text, parse_mode='Markdown')
    del context.user_data['quick_add']
    await show_main_menu(update, context, new_message=True)
    return ConversationHandler.END


# Диалог подробного добавления товара
async def add_product_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data['new_product'] = {}
    await query.edit_message_text(text="⚡️ Переход в режим подробного добавления...")
    await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text="Начинаем подробное добавление товара.\n\nВведите название. Для отмены в любой момент введите /cancel."
    )
    return ADD_NAME


async def add_product_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data['new_product']['name'] = update.message.text
    await update.message.reply_text("Отлично. Теперь введите бренд.")
    return ADD_BRAND


async def add_product_brand(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data['new_product']['brand'] = update.message.text
    keyboard = [[KeyboardButton("Кроссовки"), KeyboardButton("Одежда")]]
    await update.message.reply_text("Теперь выберите основную категорию.",
                                    reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True,
                                                                     one_time_keyboard=True))
    return ADD_CATEGORY


async def add_product_category(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    category = update.message.text.lower()
    if category not in SUBCATEGORIES:
        await update.message.reply_text("Пожалуйста, выберите категорию с помощью кнопок.")
        return ADD_CATEGORY
    context.user_data['new_product']['category'] = category
    subcats = SUBCATEGORIES[category]
    keyboard = [[KeyboardButton(s)] for s in subcats]
    await update.message.reply_text("Принято. Теперь выберите ПОДКАТЕГОРИЮ.",
                                    reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True,
                                                                     one_time_keyboard=True))
    return ADD_SUBCATEGORY


async def add_product_subcategory(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    subcategory = update.message.text
    category = context.user_data['new_product']['category']
    if subcategory not in SUBCATEGORIES.get(category, []):
        await update.message.reply_text("Пожалуйста, выберите подкатегорию с помощью кнопок.")
        return ADD_SUBCATEGORY
    context.user_data['new_product']['subcategory'] = subcategory
    await update.message.reply_text("Принято. Теперь введите описание товара.", reply_markup=ReplyKeyboardRemove())
    return ADD_DESCRIPTION


async def add_product_description(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data['new_product']['description'] = update.message.text
    await update.message.reply_text("Хорошо. Теперь отправьте фото товара.")
    return ADD_PHOTO


async def add_product_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    photo_file = await update.message.photo[-1].get_file()
    img_url = upload_to_imgbb(await photo_file.download_as_bytearray())
    if not img_url:
        await update.message.reply_text(
            "Не удалось загрузить фото. Попробуйте еще раз или отправьте /cancel для отмены.")
        return ADD_PHOTO
    context.user_data['new_product']['image_url'] = img_url
    context.user_data['new_product']['variants'] = []
    await update.message.reply_text(
        "Фото загружено! Теперь добавьте варианты.\n"
        "`Размер Цена Количество`\n\n"
        "Когда закончите, отправьте /done.",
        parse_mode='Markdown'
    )
    return ADD_VARIANTS


async def add_product_variants(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    lines = update.message.text.strip().split('\n')
    added_count = 0
    for line in lines:
        parts = line.strip().split()
        if len(parts) == 3:
            try:
                size, price, quantity = parts[0], int(parts[1]), int(parts[2])
                if 'variants' not in context.user_data['new_product']:
                    context.user_data['new_product']['variants'] = []
                context.user_data['new_product']['variants'].append(
                    {'size': size, 'price': price, 'quantity': quantity})
                added_count += 1
            except (ValueError, IndexError):
                await update.message.reply_text(f"⚠️ Строка '{line}' пропущена (неверный формат).")
    if added_count > 0:
        await update.message.reply_text(f"✅ Успешно добавлено {added_count} вариант(а/ов).\nПродолжайте или /done.")
    return ADD_VARIANTS


async def done_add_product(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    product_data = context.user_data.get('new_product')
    if not product_data or not product_data.get('variants'):
        await update.message.reply_text("Вы не добавили ни одного варианта. /cancel.")
        return ADD_VARIANTS
    conn = sqlite3.connect('shop.db', check_same_thread=False)
    cur = conn.cursor()
    cur.execute(
        'INSERT INTO products (name, brand, category, subcategory, description, image_url) VALUES (?, ?, ?, ?, ?, ?)',
        (product_data['name'], product_data['brand'], product_data['category'], product_data['subcategory'],
         product_data['description'], product_data['image_url']))
    product_id = cur.lastrowid
    for variant in product_data['variants']:
        cur.execute('INSERT INTO variants (product_id, size, price, quantity) VALUES (?, ?, ?, ?)',
                    (product_id, variant['size'], variant['price'], variant['quantity']))
    conn.commit()
    conn.close()
    await update.message.reply_text(f"✅ Товар '{product_data['name']}' добавлен!", reply_markup=ReplyKeyboardRemove())
    del context.user_data['new_product']
    await show_main_menu(update, context, new_message=True)
    return ConversationHandler.END


# Универсальная отмена для всех диалогов
async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if 'new_product' in context.user_data: del context.user_data['new_product']
    if 'quick_add' in context.user_data: del context.user_data['quick_add']
    await update.message.reply_text("Действие отменено.", reply_markup=ReplyKeyboardRemove())
    await show_main_menu(update, context, new_message=True)
    return ConversationHandler.END


# Диалог редактирования варианта
async def edit_variant_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    parts = query.data.split('_')
    context.user_data.update({
        'edit_variant_id': int(parts[4]),
        'edit_product_id': int(parts[5]),
        'edit_page': int(parts[6])
    })
    await query.edit_message_text("Введите новую ЦЕНУ. Для отмены: /cancel_edit")
    return EDIT_VARIANT_PRICE


async def edit_variant_price(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    try:
        context.user_data['edit_new_price'] = int(update.message.text)
        await update.message.reply_text("Теперь введите новое КОЛИЧЕСТВО.")
        return EDIT_VARIANT_QUANTITY
    except ValueError:
        await update.message.reply_text("Это не число. Введите корректную цену.")
        return EDIT_VARIANT_PRICE


async def edit_variant_quantity(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    try:
        new_quantity = int(update.message.text)
        variant_id, new_price = context.user_data['edit_variant_id'], context.user_data['edit_new_price']
        conn = sqlite3.connect('shop.db', check_same_thread=False)
        cur = conn.cursor()
        cur.execute("UPDATE variants SET price = ?, quantity = ? WHERE id = ?", (new_price, new_quantity, variant_id))
        conn.commit()
        conn.close()
        await update.message.reply_text("✅ Вариант обновлен!")
        query_data = f"admin_manage_variants_{context.user_data['edit_product_id']}_{context.user_data['edit_page']}"
        await update.message.reply_text("Возврат...", reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("Нажмите для возврата", callback_data=query_data)]]))
        context.user_data.clear()
        return ConversationHandler.END
    except ValueError:
        await update.message.reply_text("Это не число. Введите корректное количество.")
        return EDIT_VARIANT_QUANTITY


async def cancel_edit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Редактирование отменено.")
    query_data = f"admin_manage_variants_{context.user_data['edit_product_id']}_{context.user_data['edit_page']}"
    await update.message.reply_text("Возврат...", reply_markup=InlineKeyboardMarkup(
        [[InlineKeyboardButton("Нажмите для возврата", callback_data=query_data)]]))
    context.user_data.clear()
    return ConversationHandler.END


# Диалог добавления нового варианта
async def admin_add_variant_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    parts = query.data.split('_')
    context.user_data.update({
        'add_variant_product_id': int(parts[4]),
        'add_variant_page': int(parts[5])
    })
    await query.edit_message_text("Введите новый РАЗМЕР.\nДля отмены: /cancel_add_variant")
    return ADD_NEW_VARIANT_SIZE


async def admin_add_variant_size(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['add_variant_size'] = update.message.text
    await update.message.reply_text("Теперь введите ЦЕНУ.")
    return ADD_NEW_VARIANT_PRICE


async def admin_add_variant_price(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        context.user_data['add_variant_price'] = int(update.message.text)
        await update.message.reply_text("Теперь введите КОЛИЧЕСТВО.")
        return ADD_NEW_VARIANT_QUANTITY
    except ValueError:
        await update.message.reply_text("Это не число, введите корректную цену.")
        return ADD_NEW_VARIANT_PRICE


async def admin_add_variant_quantity(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        quantity = int(update.message.text)
        product_id = context.user_data['add_variant_product_id']
        size, price = context.user_data['add_variant_size'], context.user_data['add_variant_price']
        conn = sqlite3.connect('shop.db', check_same_thread=False)
        cur = conn.cursor()
        cur.execute("INSERT INTO variants (product_id, size, price, quantity) VALUES (?, ?, ?, ?)",
                    (product_id, size, price, quantity))
        conn.commit()
        conn.close()
        await update.message.reply_text("✅ Новый вариант успешно добавлен!")
        query_data = f"admin_manage_variants_{product_id}_{context.user_data['add_variant_page']}"
        await update.message.reply_text("Возврат...", reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("Нажмите для возврата", callback_data=query_data)]]))
        context.user_data.clear()
        return ConversationHandler.END
    except ValueError:
        await update.message.reply_text("Это не число, введите корректное количество.")
        return ADD_NEW_VARIANT_QUANTITY


async def cancel_add_variant(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Добавление отменено.")
    query_data = f"admin_manage_variants_{context.user_data['add_variant_product_id']}_{context.user_data['add_variant_page']}"
    await update.message.reply_text("Возврат...", reply_markup=InlineKeyboardMarkup(
        [[InlineKeyboardButton("Нажмите для возврата", callback_data=query_data)]]))
    context.user_data.clear()
    return ConversationHandler.END


# Диалог редактирования полей товара
async def edit_product_field_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    parts = query.data.split('_')
    field, product_id, page = parts[3], int(parts[4]), int(parts[5])
    context.user_data.update({
        'edit_product_id': product_id, 'edit_page': page, 'edit_field': field
    })
    field_map = {'name': 'название', 'brand': 'бренд', 'description': 'описание'}
    await query.edit_message_text(f"Введите новое {field_map.get(field, 'значение')}. Для отмены: /cancel_edit_field")
    return EDIT_PRODUCT_FIELD_VALUE


async def edit_product_field_receive(update: Update, context: ContextTypes.DEFAULT_TYPE):
    new_value = update.message.text
    product_id, field = context.user_data['edit_product_id'], context.user_data['edit_field']
    if field not in ['name', 'brand', 'description']:
        await update.message.reply_text("Недопустимое поле для редактирования.")
        return ConversationHandler.END
    conn = sqlite3.connect('shop.db', check_same_thread=False)
    cur = conn.cursor()
    cur.execute(f"UPDATE products SET {field} = ? WHERE id = ?", (new_value, product_id))
    conn.commit()
    conn.close()
    await update.message.reply_text("✅ Информация о товаре обновлена!")
    query_data = f"admin_view_{product_id}_{context.user_data['edit_page']}"
    await update.message.reply_text("Возврат...", reply_markup=InlineKeyboardMarkup(
        [[InlineKeyboardButton("Нажмите для возврата", callback_data=query_data)]]))
    context.user_data.clear()
    return ConversationHandler.END


async def cancel_edit_field(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Редактирование отменено.")
    query_data = f"admin_view_{context.user_data['edit_product_id']}_{context.user_data['edit_page']}"
    await update.message.reply_text("Возврат...", reply_markup=InlineKeyboardMarkup(
        [[InlineKeyboardButton("Нажмите для возврата", callback_data=query_data)]]))
    context.user_data.clear()
    return ConversationHandler.END


# Диалог редактирования фото
async def edit_product_photo_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    parts = query.data.split('_')
    context.user_data.update({
        'edit_product_id': int(parts[3]),
        'edit_page': int(parts[4])
    })
    await query.edit_message_text(
        text="Отправьте новую фотографию для товара. Для отмены введите /cancel_edit_photo"
    )
    return EDIT_PRODUCT_PHOTO


async def edit_product_photo_receive(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    product_id = context.user_data['edit_product_id']
    page = context.user_data['edit_page']
    photo_file = await update.message.photo[-1].get_file()
    img_url = upload_to_imgbb(await photo_file.download_as_bytearray())
    if not img_url:
        await update.message.reply_text("Не удалось загрузить фото. /cancel_edit_photo")
        return EDIT_PRODUCT_PHOTO
    conn = sqlite3.connect('shop.db', check_same_thread=False)
    cur = conn.cursor()
    cur.execute("UPDATE products SET image_url = ? WHERE id = ?", (img_url, product_id))
    conn.commit()
    conn.close()
    await update.message.reply_text("✅ Фотография товара успешно обновлена!")
    query_data = f"admin_view_{product_id}_{page}"
    await update.message.reply_text(
        "Возврат к управлению товаром...",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Нажмите для возврата", callback_data=query_data)]])
    )
    context.user_data.clear()
    return ConversationHandler.END


async def cancel_edit_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text("Редактирование фотографии отменено.")
    query_data = f"admin_view_{context.user_data['edit_product_id']}_{context.user_data['edit_page']}"
    await update.message.reply_text(
        "Возврат к управлению товаром...",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Нажмите для возврата", callback_data=query_data)]])
    )
    context.user_data.clear()
    return ConversationHandler.END


async def noop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.callback_query.answer()


# --- Основная функция ---
def main():
    init_db()
    application = Application.builder().token(TOKEN).build()

    # --- Диалоги ---
    add_product_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(add_product_start, pattern='^add_product_start$')],
        states={
            ADD_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_product_name)],
            ADD_BRAND: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_product_brand)],
            ADD_CATEGORY: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_product_category)],
            ADD_SUBCATEGORY: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_product_subcategory)],
            ADD_DESCRIPTION: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_product_description)],
            ADD_PHOTO: [MessageHandler(filters.PHOTO, add_product_photo)],
            ADD_VARIANTS: [CommandHandler('done', done_add_product),
                           MessageHandler(filters.TEXT & ~filters.COMMAND, add_product_variants)],
        },
        fallbacks=[CommandHandler('cancel', cancel)], per_message=False
    )

    quick_add_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(quick_add_start, pattern='^quick_add_start$')],
        states={
            QUICK_ADD_CATEGORY: [MessageHandler(filters.TEXT & ~filters.COMMAND, quick_add_category)],
            QUICK_ADD_SUBCATEGORY: [MessageHandler(filters.TEXT & ~filters.COMMAND, quick_add_subcategory)],
            QUICK_ADD_LIST: [MessageHandler(filters.TEXT & ~filters.COMMAND, quick_add_list_receive)],
        },
        fallbacks=[CommandHandler('cancel', cancel)], per_message=False
    )

    edit_variant_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(edit_variant_start, pattern=r'^admin_edit_variant_start_')],
        states={
            EDIT_VARIANT_PRICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, edit_variant_price)],
            EDIT_VARIANT_QUANTITY: [MessageHandler(filters.TEXT & ~filters.COMMAND, edit_variant_quantity)],
        },
        fallbacks=[CommandHandler('cancel_edit', cancel_edit)], per_message=False
    )

    add_variant_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(admin_add_variant_start, pattern=r'^admin_add_variant_start_')],
        states={
            ADD_NEW_VARIANT_SIZE: [MessageHandler(filters.TEXT & ~filters.COMMAND, admin_add_variant_size)],
            ADD_NEW_VARIANT_PRICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, admin_add_variant_price)],
            ADD_NEW_VARIANT_QUANTITY: [MessageHandler(filters.TEXT & ~filters.COMMAND, admin_add_variant_quantity)],
        },
        fallbacks=[CommandHandler('cancel_add_variant', cancel_add_variant)], per_message=False
    )

    edit_product_field_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(edit_product_field_start, pattern=r'^admin_edit_field_')],
        states={
            EDIT_PRODUCT_FIELD_VALUE: [MessageHandler(filters.TEXT & ~filters.COMMAND, edit_product_field_receive)]},
        fallbacks=[CommandHandler('cancel_edit_field', cancel_edit_field)], per_message=False
    )

    edit_photo_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(edit_product_photo_start, pattern=r'^admin_edit_photo_')],
        states={
            EDIT_PRODUCT_PHOTO: [MessageHandler(filters.PHOTO, edit_product_photo_receive)]
        },
        fallbacks=[CommandHandler('cancel_edit_photo', cancel_edit_photo)],
        per_message=False
    )

    # --- Регистрация обработчиков ---
    application.add_handler(CommandHandler("start", start))
    application.add_handler(add_product_conv)
    application.add_handler(quick_add_conv)
    application.add_handler(edit_variant_conv)
    application.add_handler(add_variant_conv)
    application.add_handler(edit_product_field_conv)
    application.add_handler(edit_photo_conv)

    application.add_handler(CallbackQueryHandler(show_main_menu, pattern='^main_menu$'))
    application.add_handler(CallbackQueryHandler(show_catalog, pattern='^catalog_menu$'))
    application.add_handler(CallbackQueryHandler(show_subcategories, pattern=r'^category_'))
    application.add_handler(CallbackQueryHandler(show_products, pattern=r'^subcat_'))
    application.add_handler(CallbackQueryHandler(show_product_detail, pattern=r'^product_'))

    application.add_handler(CallbackQueryHandler(show_cart, pattern=r'^cart_view$'))
    application.add_handler(CallbackQueryHandler(add_to_cart, pattern=r'^add_cart_'))
    application.add_handler(CallbackQueryHandler(clear_cart, pattern=r'^clear_cart$'))

    application.add_handler(CallbackQueryHandler(admin_panel, pattern='^admin_panel$'))
    application.add_handler(CallbackQueryHandler(list_products, pattern=r'^list_products_'))
    application.add_handler(CallbackQueryHandler(admin_view_product, pattern=r'^admin_view_'))
    application.add_handler(CallbackQueryHandler(admin_manage_variants, pattern=r'^admin_manage_variants_'))
    application.add_handler(CallbackQueryHandler(admin_confirm_delete, pattern=r'^admin_delete_confirm_'))
    application.add_handler(CallbackQueryHandler(admin_delete_product, pattern=r'^admin_delete_do_'))
    application.add_handler(
        CallbackQueryHandler(admin_delete_variant_confirm, pattern=r'^admin_delete_variant_confirm_'))
    application.add_handler(CallbackQueryHandler(admin_delete_variant_do, pattern=r'^admin_delete_variant_do_'))

    application.add_handler(CallbackQueryHandler(noop, pattern='^noop$'))

    application.run_polling()


if __name__ == '__main__':
    main()