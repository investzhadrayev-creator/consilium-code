"""Пути проверки на прошлом. Корень хранилища вычисляется от этого файла (tools/pastcheck/ -> два уровня вверх);
выход -- каталог из обязательного аргумента --out (молчаливого значения по умолчанию нет). Логики расчёта здесь нет."""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
REPORTS = ROOT + '/Reports'
GUIDANCE = REPORTS + '/pastcheck/2026-12-24/guidance_flags.json'   # вход (чтение ИИ), не расчёт
def out_dir():
    """--out DIR берётся из argv и убирается из него (остальные разборы argv не меняются)."""
    a = sys.argv
    if '--out' not in a or a.index('--out') + 1 >= len(a): sys.exit('ОТКАЗ: не задан --out КАТАЛОГ (куда писать результат)')
    k = a.index('--out'); o = os.path.abspath(a[k + 1]); del a[k:k + 2]
    os.makedirs(o, exist_ok=True); return o
