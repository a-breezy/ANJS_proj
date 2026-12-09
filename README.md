# Sonder

CCNY Fall 2026 (CSC 322, Software Engineering) team project (repo `ANJS_proj`): **Sonder**, an AI-enabled desktop bookstore built with Python and [PySide6](https://doc.qt.io/qtforpython-6/). Browse a 100-book catalogue, buy books, review them, chat with a local AI bookseller, and sign in with a password or your face.

## Contents

- [Sonder](#sonder)
  - [Contents](#contents)
  - [What it does](#what-it-does)
  - [Technologies](#technologies)
  - [How to use this app](#how-to-use-this-app)
    - [1. Prerequisites](#1-prerequisites)
    - [2. Clone and install](#2-clone-and-install)
    - [3. Optional settings (`.env`)](#3-optional-settings-env)
      - [Voice input (optional)](#voice-input-optional)
    - [4. Start the app](#4-start-the-app)
    - [5. Tour](#5-tour)
  - [Roles](#roles)
    - [Making a super-user](#making-a-super-user)
    - [What the SU sees](#what-the-su-sees)
    - [Financials (SU)](#financials-su)
    - [Demo data](#demo-data)
    - [Adding books (SU)](#adding-books-su)
  - [Ask: answers from local documents (RAG)](#ask-answers-from-local-documents-rag)
  - [Review and moderation rules](#review-and-moderation-rules)
  - [How user data is stored](#how-user-data-is-stored)
  - [Book catalogue](#book-catalogue)
  - [Running tests](#running-tests)

## What it does

- Home page with search, categories and bestsellers; guests can browse and search.
- Accounts (sign up, password sign-in, optional Face ID sign-in) with three roles: RC, VC and SU.
- Cart and a checkout flow: shipping and billing address and card, then a confirmation page with an itemized receipt, sales tax by billing ZIP, and the grand total. Order tracking and order history with *Buy again*.
- Account page: change email or password, saved shipping and billing addresses, a saved card (last 4 digits and expiry only), and **AI preferences** for the Ask assistant.
- Book reviews and star ratings with taboo-word moderation, warnings, suspensions and verified-buyer weighting.
- Super-user tools: To-Order / No-Order lists, taboo-word list, suspended accounts.
- **Ask:** chat with a local LLM (through Ollama) that knows the catalogue and, for signed-in users, their purchases and billing totals. For a super-user it also gets a bookstore financial summary (orders, sales, discounts, books sold).
- **Ask answers from the store's own documents first** (`docs/`), and says so: each reply is labelled *Answered via RAG · source: …* or *Answered by the LLM (no local document matched)*. See [RAG](#ask-answers-from-local-documents-rag).
- Two colour themes (dark navy/yellow and light mint), phone-sized or full desktop window.
- Search over titles, authors, subjects and descriptions that ranks title hits first and corrects misspellings.

Not built yet: real payment processing (cards are validated but never charged), real shipping (order status stays at "processing"), a real backend database. The Terms, Privacy and Help links on the sign-up page are text only.

## Technologies

- **Python** and **PySide6** (Qt) for the desktop GUI.
- A **local JSON file** (`.data/store.json`) for accounts, orders and reviews. It stands in for a real backend; see [How user data is stored](#how-user-data-is-stored).
- **Ollama** running a local LLM (default `llama3.2:3b`) for the Ask tab. No cloud API.
- **OpenCV and YOLO** (via `ultralytics`) for Face ID login: YOLO detects the face, OpenCV's YuNet and SFace models produce a 128-number face template.
- **faster-whisper** and **sounddevice** for voice input in the Ask tab (speech-to-text runs locally on the CPU).
- **SQLite FTS5** (in memory) for catalogue search and for retrieving passages from `docs/` (RAG).
- Catalogue data from Project Gutenberg and Open Library.

## How to use this app

### 1. Prerequisites

- **Python 3.10 or newer** (the code uses modern type syntax such as `X | None`; development used 3.13). Check with `python3 --version`.
- **Git**.
- Optional: [Ollama](https://ollama.com) for the Ask tab, a webcam plus three model files for Face ID, and a microphone for speaking to the Ask tab.

### 2. Clone and install

```bash
git clone https://github.com/a-breezy/ANJS_proj.git
cd ANJS_proj

python3 -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
```

`requirements.txt` has five packages:

| Package | Needed for |
| --- | --- |
| `PySide6-Essentials` | The whole app (required) |
| `opencv-python` | Face ID only |
| `ultralytics` | Face ID only (YOLO face detector; it pulls in PyTorch, so it is a large download) |
| `faster-whisper` | Voice input in the Ask tab only (local speech-to-text; it pulls in CTranslate2 and PyAV) |
| `sounddevice` | Voice input only (records the microphone; bundles PortAudio on macOS and Windows) |

They are installed together, and the GUI imports `cv2` and `ultralytics` only when you use Face ID, so password sign-in does not need a working camera setup. In the same way `faster-whisper` and `sounddevice` are imported only when you click the mic button; without them (or without a microphone) the Ask tab works exactly as before by typing. If you never use Face ID, you could install just `PySide6-Essentials` to save space.

### 3. Optional settings (`.env`)

Defaults work without any setup. To change them, copy the example file and edit it (`.env` is git-ignored). A value already set in your shell wins over `.env`.

```bash
cp .env.example .env
```

| Variable | Default | Meaning |
| --- | --- | --- |
| `ANJS_DATA_DIR` | `.data` | Folder that holds `store.json` (accounts, orders, reviews). Point it somewhere else for a throwaway test store. |
| `ANJS_CATALOG` | (unset) | Set to `sample` to use 8 invented test books instead of the 100-book catalogue. Also used automatically if `catalog/catalog.json` is missing. Not listed in `.env.example`; set it in your shell. |
| `ANJS_LLM_HOST` | `http://localhost:11434` | Where the Ollama server is. |
| `ANJS_LLM_MODEL` | `llama3.2:3b` | Which Ollama model the Ask tab uses. |
| `ANJS_RAG_MIN_SCORE` | `3.0` | How well a passage in `docs/` must match a question before Ask answers from it (see [RAG](#ask-answers-from-local-documents-rag)). Higher is stricter. |
| `ANJS_WHISPER_MODEL` | `small.en` | Speech model for the Ask mic button (`tiny.en`, `base.en`, `small.en`, or the multilingual `base`/`small`). Downloaded once on first use, about 465 MB for `small.en`. |
| `ANJS_MODELS_DIR` | `.data/models` | Folder with the three Face ID model files (relative paths start at the project root). |
| `ANJS_YOLO_MODEL` | `yolov8n-face.pt` | YOLO face detector file name. |
| `ANJS_YUNET_MODEL` | `face_detection_yunet_2023mar.onnx` | YuNet landmark model file name. |
| `ANJS_SFACE_MODEL` | `face_recognition_sface_2021dec.onnx` | SFace recognition model file name. |
| `ANJS_CAMERA_INDEX` | `0` | Which webcam to open. Try 1, 2, ... if the wrong one opens. |
| `ANJS_FACE_MIN_SCORE` | `0.60` | Minimum cosine similarity for a face match. |
| `ANJS_FACE_MIN_GAP` | `0.10` | Best match must beat the runner-up by this much, otherwise the scan is rejected. |
| `ANJS_FACE_SCAN_SECONDS` | `25` | How long the scan dialog waits for a face. |

#### Voice input (optional)

The **Ask** tab has a microphone button next to *Send*. Click it, say your question, click it again (or wait: it stops itself after 60 seconds). The words appear in the text box for you to check and edit; nothing is sent until you press *Send*. Transcription runs on your computer with [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (CPU, `int8`), nothing is uploaded, and the recording is kept only in memory and discarded after transcription.

* **First use downloads a model.** The first click on the mic button downloads the speech model once (about 465 MB for the default `small.en`, from Hugging Face), so you need an internet connection that one time. Afterwards it works offline. Choose another model with `ANJS_WHISPER_MODEL`.
* **macOS:** the first recording asks for microphone access. If you denied it, open *System Settings > Privacy & Security > Microphone* and allow the app you start Sonder from (Terminal, iTerm, VS Code), then restart it.
* **Linux:** `sounddevice` needs PortAudio: `sudo apt install libportaudio2` (Debian/Ubuntu).
* **Windows:** nothing extra to install; allow microphone access under *Settings > Privacy & security > Microphone* (including for desktop apps).
* If the packages are missing the button is still shown; clicking it tells you what to install (`pip install faster-whisper sounddevice`).

Model choice, measured on this project's phrases (six spoken questions with book titles and authors, generated with macOS `say`, Apple Silicon CPU, `int8`; text-to-speech is cleaner than a real voice so real-world accuracy will be lower):

| Model | Download | Time per ~4 s question | Result |
| --- | --- | --- | --- |
| `tiny.en` | ~75 MB | 0.2 s | Perfect on this clean audio, but the smallest model, so least robust to real voices and unusual names |
| `base.en` | ~145 MB | 0.4 s | "Dracula Vigram Stoker", "Frank Constine" |
| `base` | ~145 MB | 0.5 s | "Frank Constain" |
| `small` / `small.en` | ~465 MB | 1.3 s | All six correct (default: `small.en`) |

### 4. Start the app

```bash
python -m gui                  # dark theme (navy and yellow)
python -m gui --theme mint     # start in the light mint theme
```

### 5. Tour

1. **Browse and search as a guest.** The home page shows search, categories and bestsellers. Click a book to see its description, price and rating. Guests can add books to the cart and check out without an account: enter a contact email, shipping and billing addresses and a card each time (nothing is saved, and guests pay full price with no VIP discount). Guest orders are not tied to any account, so the Orders and Account tabs still ask you to sign in. Your cart is kept if you sign in or sign up.
2. **Sign up.** Choose *Sign in > Create an account*, enter a name, an email and a password of at least 8 characters. Every new account is a Registered Customer (RC), and you are signed in straight away.
3. **Sign in.** Use the **Password** tab with your email and password, or the **Face** tab for Face ID. Face ID needs model files, a webcam and a one-time enrollment: follow [FACE_ID_SETUP.md](FACE_ID_SETUP.md) (it enrolls with `python scripts/enroll_face.py`). A suspended account cannot sign in.
4. **Add to cart and check out.** Use *Add to cart* on a book card or book page (or ask the AI about a book and tap the **Add to cart** button under its reply), open the **Cart** tab and press *Checkout*.
   1. **Details:** enter the shipping address, the billing address (or tick *Same as shipping*) and a card. Anything saved on your Account page is filled in for you, and you can tick *Save* to keep new addresses or the card for next time.
   2. **Confirmation:** an itemized receipt lists each book, the subtotal, the VIP discount (VC accounts get 10% off), sales tax and the **grand total**, plus where it ships and the card used. Press *Place order*; the page then shows your order number and *View my orders*.
   - **Sales tax** is set by the **billing ZIP code** (`gui/tax.py`: approximate state rates plus a few city rates, for this class project only, not real tax advice). If a ZIP has no rate (for example Oregon, Montana, New Hampshire, Delaware, Alaska, or an unknown ZIP) the receipt says *"ZIP … is not taxable, so no sales tax was charged."*
   - No real payment is taken: the card is checked for a valid number, expiry and CVV, then only its brand, last 4 digits and expiry are kept.
5. **Orders.** The **Orders** tab has *Tracking* (orders on the way) and *History* (every book you bought, with *Buy again*). The home page shows an order tracker when you have one in progress.
6. **Reviews and ratings.** On a book card, press *Reviews & Ratings* to read reviews and post your own (1 to 5 stars plus a comment). The [rules below](#review-and-moderation-rules) apply.
7. **Ask (AI).** Open the **Ask** tab (signed-in users) and chat with the bookseller. It needs Ollama running:
   ```bash
   ollama pull llama3.2:3b     # or the model you set in ANJS_LLM_MODEL
   ollama serve                # or just open the Ollama app
   ```
   If Ollama is not running, or the model is not installed, the chat shows the exact command to run.
8. **Account page and theme.** The **Account** tab shows who you are and lets you:
   - **Change your email** (needs your current password; your orders and reviews move with it) or **change your password**.
   - **Save shipping and billing addresses** and a **card** (only the last 4 digits and expiry are stored) to speed up checkout. *Replace* or *Remove* the card any time.
   - Open **AI preferences** to tune the Ask assistant: reply length, tone, how many books it suggests, favourite categories, whether it uses your purchase history, creativity (model temperature), and a short note (for example "no horror"). Changes apply from your next message.
   - Switch *Appearance* and *Sign out*.
    You can also switch theme any time with `View > Mint theme` (Ctrl+T). Colours live in `gui/theme.py`.
9. **Sign out.** *Account > Sign out* returns you to the guest home page. Your cart and Ask history are cleared.

## Roles

| Role | Who | What they can do |
| --- | --- | --- |
| Visitor (guest) | Not signed in | Browse, search, and buy as a guest (no order history). |
| **RC** (Registered Customer) | Everyone who signs up | Buy, order history, review books, Ask tab. |
| **VC** (VIP Customer) | An RC who has made **more than 3 purchases** or spent **more than $200** | Everything an RC can, plus **10% off** every order. Promotion happens automatically at checkout. |
| **SU** (Super-User) | The first one from the command line, then by another SU in the app | Runs the store instead of shopping: the **Financials** tab, adding books, managing SU accounts, the moderation tools below and the financial summary in the Ask tab. An SU has no cart, no checkout and no Orders tab. |

### Making a super-user

Public sign-up only ever creates RC accounts, so the **first** SU is made from the command line. From the project root, either create a new SU account:

```bash
.venv/bin/python scripts/create_su.py
```

It prompts for a name, an email and a password, refuses an email that already exists, and creates the account with role SU. Or sign up in the app as usual, then promote that account:

```bash
.venv/bin/python scripts/create_su.py --promote you@example.com
```

Sign in (or sign out and back in) to get the SU tools. After that, an SU can make more SUs in the app: **Account → SU tools → Accounts** lists every account, with **Make super-user** and **Remove super-user role** buttons and a form to create a new SU account. An SU can't remove their own SU role, and the last SU can't be removed, so the store always keeps at least one.

### What the SU sees

An SU's bottom bar is **Home, Search, Ask, Financials, Add book, Account**. Super-users run the store, so they don't shop: there is no Cart or Orders tab, no *Add to cart* button, no cart badge or order tracker, and the Ask assistant shows no cart buttons. (Use a customer account to buy.) See [Financials](#financials-su) and [Adding books](#adding-books-su). On the **Account** tab, an SU also gets a **SU tools: orders, taboo words, accounts** button, which opens a dialog with four tabs:

- **Order Lists:** the **To-Order** list (books with more than 3 reviews and a weighted average above 4.0) and the **No-Order** list (more than 3 reviews and a weighted average below 2.0).
- **Taboo Words:** add or remove words from the moderation list.
- **Suspended Users:** reactivate a suspended account (this also resets its warnings to 0).
- **Accounts:** make a customer an SU, turn an SU back into a registered customer, or create a new SU account.

In the **Ask** tab, an SU is given a bookstore financial report (totals, revenue for each of the last 12 months with the change on the month before, orders per status, top books and categories by revenue, and guest against member figures, all computed from every stored order, guest orders included) and the assistant is told to use only those figures for business analysis. Remember it is a small local model, so double-check any numbers it quotes against the Financials tab.

### Financials (SU)

The **Financials** tab (`gui/pages/financials.py`, with the maths in `gui/financials.py`) is for super-users only. "Revenue" always means what customers paid, **tax included**. It has three views:

- **Overview:** tiles for total revenue, this month so far, last month (with the % change), number of orders, average order value, tax collected, discounts given and the guest against member share. Under them a bar chart of revenue for the last 12 months (empty months included), each bar labelled with its % change on the month before (the month in progress is drawn lighter and marked `*`); hover a bar for the exact figure. The chart is drawn with QPainter in the theme colours. Then the top books and top categories by revenue.
- **Orders:** every order, members' and guests', newest first, with order number, date, customer (name and email, or "Guest" and the email), items, total and status. The chips above the table filter by status and show how many orders each has, so you can see at a glance what is ready to ship and what has shipped. Select one or more rows and press **Advance selected** to move them one step along the fulfilment flow: **processing, ready to ship, shipped, delivered**. Each step also sets the order's `progress` (0.15, 0.45, 0.75, 1.0), so customers' Orders tab and Home tracker follow; a delivered order stays delivered. Older orders with another status count as processing.
- **AI insights:** suggestions worked out from the data (best and slowest month, this month's pace, average order value against last month, categories trending up or down, VIP share, guest conversion, orders waiting to ship, and books on the To-Order list), so the view is useful with Ollama off. **Generate AI insights** also streams ideas from the local model, sending it only the aggregated report: no customer names or emails. If Ollama isn't running the page says how to start it.

**Export CSV** (top right) asks for a folder and saves two files that open in Excel:

- `orders.csv`: one row per order with `order_number, date, month, customer_type, customer, status, item_count, book_titles, subtotal, discount, tax, total, billing_zip`. Dates are ISO (`2026-12-07`), money columns are plain numbers (no `$`), and `total` is what the customer paid.
- `monthly_summary.csv`: `month, orders, revenue, change_vs_previous, change_pct` for every month from the first order to now.

Both are written as UTF-8 with a byte-order mark so Excel reads them correctly, and any text cell that starts with `=`, `+`, `-`, `@`, a tab or a carriage return gets a leading `'` so Excel can't run it as a formula. The revenue in the chart, `monthly_summary.csv` and the sum of `orders.csv` totals agree.

### Demo data

To make Financials and the Ask assistant look lived-in, `scripts/seed_demo_data.py` adds about 35 demo customers (`@example.com`; RC and VC, promoted by the app's own rule), about 460 orders over the last 12 months (a quarter of them guest orders, with seasonality and a rising trend, priced with the checkout's `quote()` so discounts and tax match, statuses depending on age) and some reviews that put books on the To-Order and No-Order lists. Everything it adds is tagged `"demo": true`.

```bash
.venv/bin/python scripts/seed_demo_data.py                  # add the demo data to the normal store
.venv/bin/python scripts/seed_demo_data.py --remove         # delete exactly the demo data again
.venv/bin/python scripts/seed_demo_data.py --store PATH     # use another store.json (safer for a try-out)
```

Every demo customer's password is **`DemoPass123`** (their `@example.com` emails are listed in *Account > SU tools > Accounts*). The script first copies the store to `store.json.bak-<timestamp>`, writes everything in a single store update, and refuses to run again until you use `--remove`. Run it against a throwaway store first, for example `ANJS_DATA_DIR=/tmp/anjs-demo`.

### Adding books (SU)

The **Add book** tab has a form for the title, author, price, category (pick a shelf or type a new one), year (optional) and description. Three helpers fill it in:

- **Find online** looks the title and author up on [Open Library](https://openlibrary.org) and fills in the description and year.
- **Write with AI** asks the local model for a short description from the title, author and category.
- **Use the assistant** opens the Ask tab. Tell the assistant about the book (for example "add Dune by Frank Herbert, $12.99, science fiction"). It asks for anything that's missing (title, author, price, category and description are all required) and then fills in the Add book form for you.

Nothing is saved until you press **Add book**, and the app checks every field again however it was filled. New books get ids from 1,000,000 up, so they never clash with catalogue ids, and are saved to `catalog/user_books.json` (the generated `catalog.json` is never rewritten). They appear in Home, the category chips, search and the Ask catalogue straight away, without a restart.

## Ask: answers from local documents (RAG)

The `docs/` folder holds the store's own documents as short Markdown files: `store_info.md`, `policies.md` (store hours, checkout, tax, shipping, returns), `membership.md` (RC and VIP rules), `reviews_policy.md`, `team.md` and `faq.md`. Three more are for super-users only, in `docs/su/`: `financial_reports.md` (how the Financials tab works), `ai_suggestions.md` (a playbook of revenue levers) and `adding_books.md`. Documents hold rules and how-tos, never store figures: revenue and other numbers come only from the live Financials report.

How the Ask tab uses them (`gui/rag.py`, `gui/pages/chat.py`):

1. Every `##` section of every `docs/*.md` file is a passage, indexed in memory with SQLite FTS5 and ranked with BM25. Nothing outside `docs/` is ever read.
2. A question is "about the documents" when its best passage scores at least `ANJS_RAG_MIN_SCORE` (default **3.0**). The default was calibrated on the questions in `tests/rag_questions.json` (18 should-hit and 13 should-miss questions fall on the right side of it: the best miss scores 1.2 and the weakest hit 4.0).
3. If so, the model is told to answer **only** from the top 3 passages, and the reply is labelled **`Answered via RAG · source: faq.md, policies.md`**.
4. If not, the question goes to the model as before and the reply is labelled **`Answered by the LLM (no local document matched)`**.
5. The label is a caption the app puts above the reply. The model never writes it, and it is not sent back to the model with the conversation.
6. With Ollama off, finding the passage still works: the best passage is shown as written under the RAG label, with a short note about the model. Only a question with no matching document shows the usual "start Ollama" error.
7. `docs/su/` is searched only when the store says the signed-in user is an active super-user. Customers and guests never see it, even if they ask about the same topic.
8. The assistant never changes your cart: when a reply suggests books from the catalogue (or you type "add Dracula to my cart"), it shows an **Add to cart** button per book (up to 3, with a *View book* link) and only your click adds it. Requests to *do* something (such as "add it to my cart", or a super-user's "add the book Dune by Frank Herbert, ...") skip the documents and reach the model with its normal action rules, so they still work. Questions about how to do something ("How do I add a book?") are answered from the documents.
9. For a super-user, **Generate AI insights** in Financials also feeds the matching parts of the revenue playbook to the model next to the aggregated report (still no names or emails).

To add knowledge, add or edit a `.md` file (short paragraphs under `##` headings), then add a hit question and run the tests; if a question ends up on the wrong side of the threshold, adjust the wording or `ANJS_RAG_MIN_SCORE`.

## Review and moderation rules

These are the project spec rules the review code implements:

- **Taboo words:** a comment with 1 to 3 taboo words is accepted and each taboo word is replaced by `*` characters. A comment with **more than 3** taboo words is blocked and the author gets a warning. Repeats of the same word each count.
- **Warnings and suspension:** an **RC** who gets more than 2 warnings (the 3rd) is **suspended** and must be reactivated by an SU. A **VC** who would go past 2 warnings is instead **demoted to RC** and their warnings reset to 0. SU authors are never warned. A demoted VC has to earn VIP status again: only purchases and spending *after* the demotion count toward the next promotion (more than 3 purchases or more than $200).
- **One review per user per book:** each signed-in user has one review per book. Posting again replaces the old one.
- **Verified buyers:** if you have ordered the book, your review is marked as a verified buyer and its stars count **double** in the weighted average. Verified reviews are listed first.
- **To-Order / No-Order:** a book with more than 3 reviews and a weighted average **below 2** goes on the SU **No-Order** list; **above 4** goes on the **To-Order** list. Exactly 2.0 or 4.0 is on neither list.
- The default taboo words are `spam`, `scam`, `trash` and `idiot`; an SU can edit the list.

## How user data is stored

This is a **local prototype store, not production security.**

- **One JSON file:** `.data/store.json` in the project root, or `$ANJS_DATA_DIR/store.json` if you set `ANJS_DATA_DIR`. The `.data/` folder is git-ignored, so accounts never get committed. It does not exist until the app first saves something.
- **What it holds:**
  - `users`: per account (keyed by lower-case email) the name, email, role (`RC`, `VC` or `SU`), a **salted PBKDF2-SHA256 password hash plus its salt** (never the plain password), `shipping_address` and `billing_address` (name, street, apt, city, state, ZIP), `payment_card` (**summary only**: cardholder, brand, last 4 digits, expiry month/year; the full number and CVV are never stored), `llm_prefs` (AI preferences), `purchase_count`, `total_spent`, `warnings`, `suspended`, and optionally `face_templates`.
  - `orders`: a list of orders per user email (order number, date, status (`processing`, `ready to ship`, `shipped` or `delivered`), progress, book ids, `total` = merchandise after discount and before tax, the discount applied, and for orders placed through checkout also `subtotal`, `tax_rate`, `tax_amount`, `tax_note`, `grand_total`, the shipping and billing addresses, and the card summary). Only signed-in customers can check out, and super-users can't. Guest orders are kept in a separate `guest_orders` list with the contact email.
  - `reviews`: a list of reviews per book id (author name and email, stars, the masked comment, verified-buyer flag, weight, date).
  - `taboo_words`: the moderation word list.
  - `next_order`: the next order number (starts at 1001).
- **Face templates** are up to 4 scans per account, each a vector of 128 numbers saved as plain JSON. They are biometric data stored **unencrypted**, so treat `store.json` as private, never commit it, and delete your template if you do not want it kept (see FACE_ID_SETUP.md). Matching compares a new scan with each template by cosine similarity (`gui/face_login.py`).
- **Writes** go to a temporary file (`store.tmp`) that is then renamed over `store.json`, so a crash mid-save cannot leave a half-written file.
- **The catalogue is separate:** `catalog/catalog.json` and `catalog/covers/` are committed to the repo and read-only at runtime. See [Book catalogue](#book-catalogue). The one exception is `catalog/user_books.json`, which holds the books an SU added in the app.
- **Reset:** close the app and delete `.data/store.json`. All accounts, orders, reviews and face scans are gone (the model files in `.data/models` are separate).
- **Throwaway store:** run with another folder, for example `ANJS_DATA_DIR=/tmp/anjs-test python -m gui` (PowerShell: `$env:ANJS_DATA_DIR="C:\temp\anjs-test"; python -m gui`).

## Book catalogue

The store sells 100 public-domain books from [Project Gutenberg](https://www.gutenberg.org), picked by hand across 12 shelves, with descriptions and star ratings from [Open Library](https://openlibrary.org).

- `catalog/selection.toml`: the list of books (Gutenberg number, shelf, display title, author). Edit this to change the catalogue.
- `catalog/catalog.json` and `catalog/covers/`: built by the import script and committed, so you do not need to run it.
- `python scripts/build_catalog.py`: fetches any books new to the list (`--refresh` fetches everything again).
- `catalog/user_books.json`: books an SU added in the app ([Adding books](#adding-books-su)), merged in at start-up. `ANJS_USER_BOOKS` points it somewhere else.
- Search (`gui/search.py`) covers titles, authors, subjects and descriptions, ranks title matches highest, and corrects misspellings.
- Without `catalog.json` (or with `ANJS_CATALOG=sample`) the app uses 8 invented sample books, which is what the tests use.
- On a phone-sized window the book grid shows 2 cards per row, 3 from 540 px and 4 from 760 px (`BREAKPOINTS` in `gui/pages/catalog.py`).
- Design diagrams (collaboration and sequence) are in `assets/`.

## Running tests

No Ollama, camera or model files are needed.

```bash
QT_QPA_PLATFORM=offscreen ANJS_CATALOG=sample python -m unittest discover -s tests -v
```

On Windows PowerShell:

```powershell
$env:QT_QPA_PLATFORM="offscreen"; $env:ANJS_CATALOG="sample"; python -m unittest discover -s tests -v
```