function getRsiMeta(rsi) {
      if (rsi < 23) return { cls: 'm-red', label: 'تطرف بيعي حاد (ارتداد سريع)' };
      if (rsi <= 29) return { cls: 'm-green', label: 'ارتكاز كلاسيكي (23–29)' };
      if (rsi <= 38) return { cls: 'm-blue', label: 'إعادة اختبار قاع (30–38)' };
      if (rsi >= 70) return { cls: 'm-red', label: 'تشبّع شراء (حذر/بيع)' };
      if (rsi >= 55) return { cls: 'm-orange', label: 'زخم إيجابي' };
      return { cls: 'm-blue', label: 'محايد' };
    }