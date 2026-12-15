---
version: "DESIGN.md"
name: Corporate Dark
description: Тёмная версия корпоративной системы для выступлений на сцене и экранах — графитовый холст, светлый текст, электрический синий и бирюзовый акценты. Для конференций, демо продуктов и стратегических сессий.

colors:
  primary: "#4d7cff"
  on-primary: "#ffffff"
  canvas: "#0e1116"
  canvas-soft: "#171b22"
  surface: "#1d222b"
  on-dark: "#eef1f5"
  text: "#d5dae1"
  text-muted: "#8b95a3"
  hairline: "#2a313c"
  accent-teal: "#2ad4c4"
  accent-orange: "#ffa45c"
  accent-purple: "#a48bff"

typography:
  display:
    fontFamily: Manrope
    fontSize: 64px
    fontWeight: 700
  heading:
    fontFamily: Manrope
    fontSize: 40px
    fontWeight: 700
  body:
    fontFamily: Inter
    fontSize: 24px
    fontWeight: 400

rounded:
  md: 12px

slides:
  company: COMPANY
  logo: logo.svg
  confidentiality: ""
  googleFonts: ["Manrope:wght@600;700", "Inter:wght@400;600;700"]
  # Manrope/Inter нет в Windows по умолчанию — в PPTX используем Segoe UI, HTML грузит веб-шрифты
  fonts:
    pptxHeading: Segoe UI Semibold
    pptxBody: Segoe UI
  colors:
    inverse: "#151a22"
  chartPalette: ["#4d7cff", "#2ad4c4", "#ffa45c", "#a48bff", "#8b95a3"]
  rules:
    maxBullets: 5
    maxWordsPerSlide: 50
---

# Corporate Dark

## Характер
Сценический режим: крупно, контрастно, минимум текста. Слайд читается с последнего ряда за 3 секунды.

## Цвет
Фон `canvas` #0e1116, карточки `canvas-soft`. Текст `on-dark`/`text`. Акцент `primary` #4d7cff — ключевая цифра или серия; `accent-teal` — вторая серия, позитив.

## Типографика
Заголовки Manrope 700, текст Inter 400. Заголовки короче, чем в светлой версии: до 6–8 слов.

## Правила
- Не более 5 пунктов и 50 слов на слайд; остальное — в заметки.
- Предпочитать metrics, chart, quote и timeline спискам.
- Никаких белых подложек и фотографий со светлым фоном без затемнения.
