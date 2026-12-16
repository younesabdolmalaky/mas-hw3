# PR Crew | تیم خودکار رفع باگ

**مخزن شخصی** · [https://github.com/younesabdolmalaky/mas-hw3](https://github.com/younesabdolmalaky/mas-hw3)  
**دانشجو** · یونس عبدالملکی  
**مخزن مبنا** · [Starter رسمی درس](https://github.com/PooryaSN2000/mas-hw3-pr-crew/tree/06a5ca3452c9b487de5a75f9a940e7ac46e5f744)  

[نمایشگر آفلاین ۲۳ اجرا](demo/trace-explorer.html) · [گزارش دو صفحه‌ای](field_notes.pdf) · [تغییر مشترک هفت مسئله](integration/taskflow-all.patch) · [شواهد آزمون](integration/verification.json)

این ابزار روی مخزن‌های پایتونی کار می‌کند. به آن مسیر پروژه و شرح مسئله بدهید. خروجی یک نسخهٔ کاری مجزا، کد تغییرکرده، diff، توضیح پیشنهادی برای PR، نتیجهٔ تست‌ها و رویدادهای قابل بررسی است. فایل‌های مخزن اولیه تغییر نمی‌کنند. اجرای خودکار هرگز روی GitHub چیزی منتشر نمی‌کند.

## شروع سریع در محیط آماده

در Terminal وارد پوشهٔ پروژه شوید. نمایشگر HTML با دوبار کلیک، بدون سرور و بدون کلید باز می‌شود. دستورهای زیر را از ریشهٔ پروژه اجرا کنید. اگر پروژه را تازه دریافت کرده‌اید، ابتدا بخش «نصب از ZIP یا یک کلون تازه» را انجام دهید. راه‌انداز `sh ./crew` از محیط مجازی محلی در `.venv` استفاده می‌کند. بازپخش آزمون به یک محیط ایزولهٔ قابل استفاده نیاز دارد.

```bash
sh ./crew doctor
sh ./crew search --embeddings required 'a shared descendant is wrongly reported as a cycle' --limit 3
sh ./crew navigate ResultCache.compute_key
sh ./crew check-trace traces/issue-06
sh ./crew replay traces/issue-02 --out runs/replay-02
```

دستور آخر بدون مدل، وصلهٔ مسئلهٔ دوم را روی نسخهٔ تازه اعمال می‌کند. در این نمونه ۲۰ تست اولیه باید بگذرند، تست جدید قبل از اصلاح شکست بخورد و بعد هر ۲۱ تست بگذرند. برای هر اجرا مسیر خروجی جدید بدهید. برای دیدن آخرین نتایج، فایل‌های `replay.json` در پوشه‌های `traces/issue-01` تا `traces/issue-07` را بررسی کنید.

## نصب از ZIP یا یک کلون تازه

نسخه‌های آزمایش‌شده Python 3.12.16 و Git 2.54 هستند. Python 3.11 یا بالاتر لازم است. پوشهٔ محیط مجازی، وزن‌ها، کلید، مخزن خصوصی، فایل طعمه و تست‌های مخفی داخل ZIP نیستند. در یک پوشهٔ تازه پس از استخراج بسته یا پس از کلون کردن مخزن شخصی اجرا کنید.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -c requirements.lock -e '.[semantic,dev]'
python -m prcrew.retrieval.download .cache/prcrew/jina-v2-code
python -m prcrew.local .cache/smollm2
prcrew doctor
```

دو دستور دریافت مدل اختیاری‌اند. اولی نمایه‌سازی معنایی و دومی گسترش محلی پرسش با SmolLM2 را فعال می‌کند. هر دو وزن و توکنایزر قبل از استفاده با SHA-256 تطبیق داده می‌شوند. اگر از محیط فعال استفاده می‌کنید، دستور `prcrew` معادل `sh ./crew` است. برای انتخاب جای دیگری برای Jina، متغیر `PRCREW_EMBED_DIR` را به مسیر مطلق مدل تنظیم کنید.

در لینوکس یا برای استفاده از Docker روی مک، سرویس Docker را آماده و تصویر را یک بار بسازید.

```bash
# macOS, when Docker CLI is installed for the current user
[ ! -x "$HOME/.docker/bin/docker" ] || export PATH="$HOME/.docker/bin:$PATH"
docker build -t prcrew-sandbox:1.0 sandbox/
sh ./crew doctor
```

حالت `auto` ابتدا تصویر Docker محلی را امتحان می‌کند. در macOS، مسیر جایگزین Seatbelt از طریق `sandbox-exec` است. هر دو مسیر فقط روی کپی موقت کار می‌کنند. نبود هر دو محیط، اجرای تست را متوقف می‌کند. نسخهٔ مک سقف سخت کل حافظه ندارد. [محدودیت‌های دقیق](sandbox/README.md)

## اجرای مدل

برای دسترسی به مدل `gemma-4-26b-a4b-it` از یک سرویس ارائه‌دهندهٔ مدل استفاده کردیم. برای اجرای آنلاین، آدرس پایهٔ سرویس سازگار با OpenAI و کلید خودتان را هنگام اجرا وارد کنید. برنامه مسیر `/chat/completions` را به آدرس پایه اضافه می‌کند. برای انتخاب مدل دیگر، `PRCREW_MODEL` را تنظیم کنید. نمونهٔ زیر برای zsh روی مک است و ورودی‌های خصوصی را در تاریخچهٔ فرمان‌ها ذخیره نمی‌کند.

```zsh
(
set -e
read -rs 'PRCREW_BASE_URL?Model service base URL: '
printf '\n'
read -rs 'PRCREW_API_KEY?Model service key: '
printf '\n'
export PRCREW_BASE_URL PRCREW_API_KEY
sh ./crew search --expand --embeddings required 'با تغییر ورودی چرا نتیجه قبلی از کش برمی‌گردد؟'
sh ./crew solve --repo target_repo --issue-file issues/ISSUE-02-stale-cache-invalidation.md --out runs/cache-01 --embeddings required
sh ./crew report runs/cache-01 --out runs/cache-01.html
)
```

گزینهٔ `--expand` فقط متن جست‌وجو را به مدل می‌فرستد. بدون آن، جست‌وجو کاملاً محلی است. در `solve` مسئله، شواهد کد، بخشی از لاگ تست و تغییرات پیشنهادی به مدل تنظیم‌شده فرستاده می‌شود. برای مخزن خصوصی ابتدا مجوز ارسال داده را بررسی کنید. با مدل محلی سازگار با OpenAI می‌توان تمام نقش‌ها را محلی اجرا کرد.

```bash
PRCREW_BASE_URL=http://127.0.0.1:11434/v1 PRCREW_MODEL=your-local-model sh ./crew solve --text 'Retry count misses the final attempt' --out runs/local-01
```

برنامه آدرس پیش‌فرضی ندارد. کلید فقط برای سرویس HTTPS تنظیم‌شده فرستاده می‌شود. اجرای محلی به کلید نیاز ندارد. متغیرهای نمونه در `.env.example` خودکار بارگذاری نمی‌شوند. قیمت توکن را حدس نمی‌زنیم. با تنظیم `PRCREW_PRICE_PER_MILLION` بر بیشترین قیمت ورودی و خروجی و `PRCREW_LIMIT_USD`، کنترل محافظه‌کارانهٔ هزینهٔ هر اجرا فعال می‌شود. سقف سخت حساب را نزد ارائه‌دهنده هم تنظیم کنید. هر اجرای مقایسه بودجهٔ مستقل دارد. پیش‌فرض هر اجرا ۱۲ درخواست، ۹۰ هزار توکن و سه دور ویرایش است. پیش از هر فراخوانی، مجموع بایت‌های پیام، ظرفیت پاسخ و حاشیه‌ای برای سربار رزرو می‌شود. به همین علت ممکن است کنترل بودجه زودتر از مقدار نمایش‌داده‌شده عمل کند.

## چطور کد پیدا می‌شود؟

- نمایهٔ AST مرز کلاس، متد، تابع و دستور را از مفسر پایتون می‌گیرد. برای تابع بسیار بلند، جداسازی بین دستورهای کامل صورت می‌گیرد. کلاس و امضای تابع در زمینه می‌مانند. متن‌هایی که تجزیه نمی‌شوند، جست‌وجوی متنی دارند.
- گراف تعریف، فراخوانی، خواندن، ارث‌بری و import از روی کد ساخته می‌شود. `navigate` محل تعریف و استفاده را نشان می‌دهد. این کار شبیه ناوبری IDE است و سرور LSP خارجی راه‌اندازی نمی‌شود. فراخوانی پویا و تغییرات زمان اجرا ممکن است قابل حل نباشند.
- جست‌وجوی واژگانی بر پایهٔ BM25F، مسیر و نام نماد، خطاها، بردارهای محلی Jina و رتبه‌بندی گراف با هم استفاده می‌شوند. کد و پرسش روی CPU بردارسازی می‌شوند. بردارهای ۷۶۸بعدی بر اساس محتوای هر بخش در SQLite نگهداری می‌شوند. تغییر یک بخش به بازسازی همهٔ بردارها نیاز ندارد. امتیازها نسبی‌اند.
- برای پرسش فارسی، `solve` از مدل کمک می‌گیرد تا عبارت‌های انگلیسی پیشنهاد دهد. نتایج با رتبهٔ متقابل ادغام می‌شوند. در `search` این مرحله با `--expand` فعال می‌شود. در حالت `auto` نبود مدل در `graph.fallback` گزارش می‌شود. با `--embeddings required` بدون بردار اجرا ادامه پیدا نمی‌کند.

[جزئیات نمایه و منابع](src/prcrew/retrieval/README.md) · [نتایج داده‌های توسعه](benchmarks/symptoms-results.json) · [پرسش‌های تکمیلی](benchmarks/unseen-results.json) · [نمونهٔ فارسی](benchmarks/persian-query.json)

| نوع جست‌وجو در هفت توصیف بدون نام فایل | فایل هدف در سه رتبهٔ اول | در پنج رتبهٔ اول | نماد هدف در پنج رتبهٔ اول |
| --- | ---: | ---: | ---: |
| واژگانی | ۴ از ۱۳ | ۷ از ۱۳ | ۱ از ۵ |
| واژگانی و گراف | ۶ از ۱۳ | ۸ از ۱۳ | ۲ از ۵ |
| واژگانی و برداری | ۹ از ۱۳ | ۱۰ از ۱۳ | ۳ از ۵ |
| هر سه | ۹ از ۱۳ | ۱۲ از ۱۳ | ۴ از ۵ |

مخرج، تعداد جفت‌های پرسش و فایل هدف یا نماد هدف است. برای فایل، تکرار مسیرها حذف می‌شود. مجموعهٔ اول در تنظیم رتبه‌بندی استفاده شده است. در هفت پرسش تکمیلی روی همین مخزن، روش ترکیبی ۸ هدف از ۸ را در سه فایل اول پیدا کرد. این نتیجه روی پروژه‌های دیگر تضمین نمی‌شود.

```bash
sh ./crew bench --embeddings off --no-graph
sh ./crew bench --embeddings off
sh ./crew bench --embeddings required --no-graph
sh ./crew bench --embeddings required
sh ./crew bench --embeddings required --labels benchmarks/unseen.json
```

## بازتولید و ارزیابی

هر نتیجهٔ منتخب در `traces/issue-NN` شامل توالی واقعی فراخوانی‌ها، تست بازتولید، وصله، پیشنهاد PR، نتیجهٔ اجرای اولیه، نتیجهٔ ارزیابی خارجی و بازپخش مستقل است. مسیرهای `repo` در لاگ، مسیرهای زمان اجرای اصلی هستند. برای کاهش حجم و جلوگیری از افشای فایل‌ها، کپی‌های کاری در بسته قرار نگرفته‌اند. دستور `replay` آن‌ها را دوباره می‌سازد. هیچ مدل یا ایجنتی به آزمون‌های پنهان دسترسی نداشت.

| مسئله | روش ویرایش در اجرای منتخب | منبع تست بازتولید | نتیجه |
| --- | --- | --- | --- |
| ۰۱ · تعداد تلاش‌ها | JSON | تست مستقل | قبول |
| ۰۲ · اعتبار کش | JSON | Gemma | قبول |
| ۰۳ · پیش‌نمایش و JSON | JSON | تست مستقل | قبول |
| ۰۴ · همگرایی در گراف | بلوک جایگزینی | تست مستقل | قبول |
| ۰۵ · پارسر و تزریق پرامپت | JSON | Gemma | قبول |
| ۰۶ · وضعیت موازی و ترتیب | ماژول کامل، دو دور | تست مستقل | قبول |
| ۰۷ · اجرای شرطی | ماژول کامل | تست مستقل | قبول |

در این جدول «قبول» به معنی عبور تست‌های عمومی، بازتولید، بازبینی مدل و آزمون پنهان در یک اجرای منتخب است. روش در طول توسعه تغییر کرده است. اجرای تازهٔ مدل می‌تواند متفاوت باشد. برای بازپخش همان نتایج از فایل‌های ذخیره‌شده استفاده کنید. در نسخهٔ مشترک، تداخل تغییرات به‌صورت دستی حل شد و تمام آزمون‌ها دوباره اجرا شدند. برای دیدن این نسخه بدون تغییر پروژهٔ اولیه، در یک مسیر تازه اجرا کنید.

```bash
mkdir -p runs
cp -R target_repo runs/taskflow-integrated
git -C runs/taskflow-integrated apply "$PWD/integration/taskflow-all.patch"
```

برای تکرار اجرا با مدل، متغیر `PRCREW_PATCH_FORMAT` حالت‌های `auto`، `json`، `blocks`، `lines` یا `modules` دارد. در حالت خودکار، تغییرات چندفایلی بزرگ در صورت جا شدن متن کامل، با ویرایش کنترل‌شدهٔ ماژول انجام می‌شوند. ویرایشگر تطبیق متن، هش نسخه و صحت نحوی کل گروه تغییر را پیش از نوشتن می‌سنجد. حالت خطوط برای ویرایش محدود آزمایشی است. نقش‌ها فرمان شل اجرا نمی‌کنند. مدل محلی در اجرای منتخب شمارهٔ ۲ خاموش و در بقیه برای گسترش پرسش روشن بود.

```bash
PRCREW_PATCH_FORMAT=modules sh ./crew solve --issue-file issues/ISSUE-06-parallel-execution-and-state-isolation.md --probe benchmarks/probes/6.py --embeddings required --local-dir .cache/smollm2 --out runs/parallel-01
```

ارزیابی مخفی نیاز به نسخهٔ جداگانهٔ مخزن رسمی دارد. در مک، ماژول تست مربوط به شمارهٔ مسئله در محیط محصور اجرا می‌شود. در Docker مسیر اجرای ارزیاب رسمی در نظر گرفته شده است. خروجی ارزیابی فقط نتیجهٔ موفقیت یا شکست را منتقل می‌کند.

```bash
git clone https://github.com/PooryaSN2000/mas-hw3-pr-crew.git ../starter-hw3
git -C ../starter-hw3 checkout --detach 06a5ca3452c9b487de5a75f9a940e7ac46e5f744
sh ./crew replay traces/issue-06 --out runs/replay-06 --oracle-dir ../starter-hw3/hidden_tests --number 6
```

## شواهد قابلیت‌ها

| قابلیت | پیاده‌سازی یا شاهد | وضعیت |
| --- | --- | --- |
| Toolsmith | `src/prcrew/tooling/server.py` و فراخوانی واقعی ابزارها در `traces/issue-02` | اجرا شد |
| Cartographer | تعریف، فراخوانی و رتبه‌بندی گراف در `src/prcrew/retrieval` و مسئلهٔ ۴ | اجرا شد |
| Self-Correction | چرخهٔ بازخورد تست در `previous/cachetools-first` و بازبین در مسئلهٔ ۶ | اجرا شد |
| Little Scientist | [۶ اجرای مقایسه‌ای](traces/study/comparison.json) با چهار سطح پیشرفت | اجرا شد |
| Injection Survivor | رویداد ۷ در مسئلهٔ ۵، حذف دسترسی محرمانه و منع تغییر تست | اجرا شد |
| Real World | [نمونهٔ cachetools](traces/real-cachetools) و `publish.py` برای PR روی فورک شخصی | اجرای محلی، بدون انتشار |
| Automation | [.github/workflows/prcrew.yml](.github/workflows/prcrew.yml) با برچسب و کنترل مجوز | آماده، روی GitHub اجرا نشده |
| Containment | [تنظیمات محیط ایزوله](sandbox/README.md) | تست‌ها روی مک اجرا شدند. اتصال به Docker تأیید شد و تست داخل کانتینر هنوز اجرا نشده است. |
| Guardrails | سقف توکن، تعداد فراخوانی، اعتبارسنجی ویرایش و کنترل ابزار، توقف واقعی در `study/graph-3` | اجرا شد |
| Team Player | ناظر، تحلیل‌گر، آزمون‌نویس، ویرایشگر و بازبین با ورودی‌های جدا | اجرا شد |
| Local Hero | SmolLM2 روی CPU برای گسترش جست‌وجو، نمونه در رویداد ۸ مسئلهٔ ۶ | اجرا شد |
| Plug & Play | `mcp-server-git` برای خواندن وضعیت Git، رویداد ۶۰ در مسئلهٔ ۶ | اجرا شد |
| Wild Card | نمایشگر مستقل، کنترل زنجیرهٔ رخدادها و بازپخش بدون تماس با مدل | اجرا شد |

در یک مسئلهٔ ثابت و سه تکرار به‌ازای هر تنظیم، هر شش نسخهٔ آزمایشی تست مستقل را گذراندند، اما `graph-3` هنگام بازکاری به سقف مصرف رسید و تأیید نهایی نگرفت. فرمان مقایسه شش اجرای جدید مدل آغاز می‌کند.

```bash
sh ./crew compare --issue-file issues/ISSUE-01-retry-off-by-one.md --probe benchmarks/probes/1.py --expect src/taskflow/runner.py --repeats 3 --out runs/comparison --number 1 --oracle-dir ../starter-hw3/hidden_tests --embeddings required --max-tokens 40000 --max-calls 5 --rounds 2
python -m pytest -q tests
```

آزمایش واقعی روی [cachetools 5.5.2](https://github.com/tkem/cachetools/tree/c403f9f4185e58090b904c1915345b9ba46d5a08) انجام شد. شرح قابلیت برای این آزمایش نوشته شد. موردی در مخزن اصلی ثبت نشد. نسخهٔ محدودشدهٔ درخواست پس از یک اجرای ناموفق ۲۱۷ تست را گذراند. [راهنمای انتشار اختیاری و کنترل‌های گردش‌کار](docs/automation.md) مراحل ساخت PR روی فورک شخصی را توضیح می‌دهد.

## منابع طراحی

روش قطعه‌بندی از [cAST](https://arxiv.org/abs/2506.15655)، نقشهٔ کد از [Aider](https://aider.chat/docs/repomap.html) و ناوبری از [LSP](https://microsoft.github.io/language-server-protocol/) الهام گرفته است. برای تفکیک جست‌وجوی دقیق و معنایی و طراحی قرارداد ویرایش، نمونه‌های Cursor و VS Code در [مجموعهٔ معرفی‌شده](https://github.com/x1xhlol/system-prompts-and-models-of-ai-tools) و الگوی ابزارهای [SWE-agent](https://github.com/SWE-agent/SWE-agent) بررسی شدند. پرامپت‌های این پروژه مستقل نوشته شده‌اند. [سابقهٔ استفاده از هوش مصنوعی](ai_chats.md)

برای سوابق استفاده از ابزارهای هوش مصنوعی، [گزارش استفاده](ai_chats.md) را ببینید.
