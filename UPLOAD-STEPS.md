# رفع إصلاحات v6.8

ارفعها قبل افتتاح الاثنين (النسخة v6.8-8، وفيها ملف جديد اسمه `liquid_wave2.py`). لا ترفع `data.json` ولا `.env`، ولا تشغّل `enable_coiling_tg.py` مرة ثانية لأنه يعدّل ملفات السيرفر.

1. نسخة احتياطية على السيرفر:

       sudo cp -a /opt/stock-radar /opt/stock-radar-backup-$(date +%F-%H%M)

2. انسخ كل ملفات `.py` من هذا المجلد إلى `/opt/stock-radar`، وضع `index.html` مكان ملف الموقع الحالي عندك، وارفع نفس الملفات مع `setup_vps.sh` إلى GitHub. لا تشغّل `setup_vps.sh`، فهو للتثبيت على سيرفر جديد فقط.

3. فحص سريع قبل التشغيل:

       cd /opt/stock-radar && ./venv/bin/python -m py_compile *.py && echo OK

4. تشغيل ومتابعة السجل:

       radar-ctl restart
       radar-ctl logs

   المفروض ما يظهر `FULL SCAN ERROR`. وفي جلسة السوق الرسمي يظهر سطر `[REGIME v6.8]` كل دورة.

5. أخبار الطروحات: افتح `/opt/stock-radar/wire_shield_state.json` وشوف `ok_feeds`. من جهازي اشتغل مصدران من 5 لأن GlobeNewswire يرفض الطلبات الآلية (403).

## الرجوع للنسخة السابقة

استبدل اسم المجلد باسم نسختك الاحتياطية:

       sudo cp -a /opt/stock-radar-backup-XXXX/*.py /opt/stock-radar/
       radar-ctl restart
