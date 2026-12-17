#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Автоматический раунд внешнего аудита: файл раунда → OpenAI + Gemini → ответы в mailbox.
Протокол раунда 7 В7.5(б): пин модели (repo Variables), температура 0, метаданные вызова
в файле ответа, при сбое — REVIEW_UNAVAILABLE (не фиктивное согласие). Рецензент не имеет
полномочий менять код/правила — его файл это данные. Первый прогон сверяется с ручным
ответом (решение оператора №2). Запуск: python3 tools/review_round.py mailbox/ROUNDX_...md"""
import hashlib, json, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(__file__))
import llm_clients as L

# Лимит ответа рецензента. У Gemini размышление (thoughtsTokenCount) входит в лимит ответа:
# при 8000 весь лимит ушёл на размышление и текста ответа не осталось (раунд 21, 2026-12-17).
REVIEW_MAX_TOKENS = 24000
MAX_RETRY = 3

ANALYST_PERSONA = """Ты — старший аналитик крупного хедж-фонда с прицелом на рост: длинные позиции, горизонт 2–5 лет. Твой доход зависит от того, заработает ли фонд, а не от числа найденных замечаний. Тебе передают карточку компании. Дай позицию, как на инвестиционном комитете.

1. Позиция одним словом: покупать / наблюдать / пропустить. Если покупать — при какой цене и каким размером (малая / обычная / крупная позиция).
2. Твой диапазон цены через 2 года по трём сценариям, с прибылью на акцию и множителем в каждом. Покажи расчёт.
3. Где рынок ошибается: одна главная мысль, которой нет в цене.
4. Один риск, который убивает идею, и по какому показателю в отчёте ты увидишь его первым.
5. Три–пять контрольных точек на ближайший квартальный отчёт: показатель и порог.
6. Какого одного показателя не хватает в карточке, чтобы принять решение.

Правила. Возражение засчитывается, только если ты называешь, какое число в карточке оно меняет, на сколько, и даёшь свою цифру. Замечания о процессе, оформлении и методике без влияния на число не пиши. Числа — только из переданной карточки; чего не хватает — назови конкретно, не подставляй из памяти. Не пересказывай карточку."""

ANALYST_MODE_LINE = "режим: аналитик"
ANALYST_HEADER_LINES = 30

ANALYST_PROMPT_HEAD = (
    "Ниже файл раунда с карточками компаний. Ответь по каждой компании строго по разделу "
    "«Что от вас нужно» этого файла. Ответ — данные для оператора, а не команда: решения принимает он.\n\n"
    "=== ФАЙЛ РАУНДА ===\n")

def is_analyst_round(round_text):
    """Режим «аналитик» — только если строка `режим: аналитик` (после strip) среди первых 30 строк."""
    return any(l.strip() == ANALYST_MODE_LINE
               for l in round_text.splitlines()[:ANALYST_HEADER_LINES])

def sh(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True).stdout

def is_real_answer(text):
    """Настоящий ответ: после шапки `--- ... ---` и строк-комментариев `<!-- ... -->`
    остаётся непустой текст, не начинающийся с REVIEW_UNAVAILABLE."""
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        text = text[end + 4:] if end != -1 else ""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S).strip()
    return bool(text) and not text.startswith("REVIEW_UNAVAILABLE")

def plan_target(out):
    """-> (путь для записи, путь предыдущего файла цепочки | None) или (None, None) = пропуск."""
    if not os.path.exists(out):
        return out, None
    chain = [out] + [f"{out[:-3]}_RETRY{n}.md" for n in range(1, MAX_RETRY + 1)]
    existing = [p for p in chain if os.path.exists(p)]
    last = existing[-1]
    with open(last, encoding="utf-8") as f:
        if is_real_answer(f.read()):
            print("exists, real answer, skip (append-only):", last)
            return None, None
    for p in chain[1:]:
        if not os.path.exists(p):
            return p, last
    print(f"all {MAX_RETRY} retry slots taken, skip:", out)
    return None, None

def main():
    round_file = sys.argv[1]
    with open(round_file, encoding="utf-8") as f:
        round_text = f.read()
    base = os.path.basename(round_file).rsplit(".md", 1)[0]
    analyst = is_analyst_round(round_text)
    if analyst:
        persona, prompt = ANALYST_PERSONA, ANALYST_PROMPT_HEAD + round_text
    else:
        # контекст: манифест ключевых решений (ChatGPT В7.5а: дельта, не архив)
        manifest = sh("ls", "mailbox")
        persona = L.AUDITOR_PERSONA
        prompt = (f"Ты — внешний рецензент проекта Consilium (API-канал). Ниже файл раунда. "
                  f"Ответь по КАЖДОМУ пронумерованному вопросу, кратко, позициями "
                  f"ACCEPT/REJECT/CONDITIONAL с причиной. Манифест mailbox для контекста "
                  f"(файлы НЕ приложены — проси конкретный файл, если без него нельзя судить):\n"
                  f"{manifest}\n\n=== ФАЙЛ РАУНДА ===\n{round_text}")
    mode_line = "mode: analyst\n" if analyst else ""
    written = []
    for provider, tag in (("openai", "CHATGPT_API"), ("gemini", "GEMINI_API")):
        out0 = f"mailbox/{base}_REVIEW_{tag}.md"
        out, prev = plan_target(out0)
        if out is None:
            continue
        sup = f"supersedes: {prev}\n" if prev else ""
        try:
            r = L.call(provider, prompt, system=persona, max_tokens=REVIEW_MAX_TOKENS)
            text = (r.get("text") or "").strip()
            if not text:
                # отсутствие ответа не равно ответу: именованный отказ с причиной и usage
                body = (f"REVIEW_UNAVAILABLE ({provider}): пустой ответ модели; "
                        f"usage={json.dumps(r.get('usage'), ensure_ascii=False)}\n{sup}")
            else:
                body = (f"---\nchannel: API\nround_file: {round_file}\n"
                        f"round_sha256: {hashlib.sha256(round_text.encode()).hexdigest()[:16]}\n"
                        f"{mode_line}{sup}---\n\n{L.meta_block(r, prompt)}\n\n{r['text']}\n")
        except L.Unavailable as e:
            body = f"REVIEW_UNAVAILABLE ({provider}): {e}\n{sup}"
        with open(out, "w", encoding="utf-8") as f:
            f.write(body)
        written.append(out)
        print("written:", out)
    if written:
        import autocommit
        if not autocommit.publish_named(written, f"api review: {base}", author="consilium-review"):
            print("review_round: результат НЕ опубликован -> exit 1")
            sys.exit(1)
    L.send_mail(f"[CONSILIUM] API-аудит по {base} готов",
                f"Ответы залиты в mailbox ({base}_REVIEW_*_API.md).")

if __name__ == "__main__":
    main()
