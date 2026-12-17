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
    # контекст: манифест ключевых решений (ChatGPT В7.5а: дельта, не архив)
    manifest = sh("ls", "mailbox")
    prompt = (f"Ты — внешний рецензент проекта Consilium (API-канал). Ниже файл раунда. "
              f"Ответь по КАЖДОМУ пронумерованному вопросу, кратко, позициями "
              f"ACCEPT/REJECT/CONDITIONAL с причиной. Манифест mailbox для контекста "
              f"(файлы НЕ приложены — проси конкретный файл, если без него нельзя судить):\n"
              f"{manifest}\n\n=== ФАЙЛ РАУНДА ===\n{round_text}")
    written = []
    for provider, tag in (("openai", "CHATGPT_API"), ("gemini", "GEMINI_API")):
        out0 = f"mailbox/{base}_REVIEW_{tag}.md"
        out, prev = plan_target(out0)
        if out is None:
            continue
        sup = f"supersedes: {prev}\n" if prev else ""
        try:
            r = L.call(provider, prompt, system=L.AUDITOR_PERSONA, max_tokens=REVIEW_MAX_TOKENS)
            text = (r.get("text") or "").strip()
            if not text:
                # отсутствие ответа не равно ответу: именованный отказ с причиной и usage
                body = (f"REVIEW_UNAVAILABLE ({provider}): пустой ответ модели; "
                        f"usage={json.dumps(r.get('usage'), ensure_ascii=False)}\n{sup}")
            else:
                body = (f"---\nchannel: API\nround_file: {round_file}\n"
                        f"round_sha256: {hashlib.sha256(round_text.encode()).hexdigest()[:16]}\n"
                        f"{sup}---\n\n{L.meta_block(r, prompt)}\n\n{r['text']}\n")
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
