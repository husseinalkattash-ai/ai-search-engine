# استخدام نسخة بايثون خفيفة
FROM python:3.9-slim

WORKDIR /app

# 1. تثبيت مكتبات النظام الضرورية لـ Postgres
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# 2. تحديث pip لضمان عدم حدوث مشاكل توافقية
RUN pip install --upgrade pip

# نسخ ملف المتطلبات
COPY requirements.txt .

# 3. تثبيت PyTorch CPU (الحل الجذري للمشكلة)
# --default-timeout=1000: يمنع فشل التحميل بسبب الوقت الطويل
# --no-cache-dir: يمنع امتلاء الذاكرة المؤقتة (وهو السبب الرئيسي لخطأ exit code 2)
RUN pip install --no-cache-dir --default-timeout=1000 torch --index-url https://download.pytorch.org/whl/cpu

# 4. تثبيت باقي المكتبات (الآن سيكون التثبيت سريعاً لأن torch موجود مسبقاً)
RUN pip install --no-cache-dir -r requirements.txt

# 5. تحميل الموديل مسبقاً (Cache)
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('intfloat/multilingual-e5-small')"

# نسخ باقي الكود
COPY . .

# فتح المنفذ
EXPOSE 8000

# أمر التشغيل
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]