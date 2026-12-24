---
version: "DESIGN.md"
name: Городские линии
description: Обзор для правления городского транспортного предприятия
colors:
  primary: "#24764A"
  on-primary: "#FFFFFF"
  inverse: "#0E2A1E"
  ink: "#10251B"
  text: "#24352C"
  text-muted: "#55675D"
  canvas: "#FFFFFF"
  canvas-soft: "#EBF3EE"
  hairline: "#C8DCCF"
typography:
  display:
    fontFamily: Arial
    fontWeight: 700
  heading:
    fontFamily: Arial
    fontWeight: 700
  body:
    fontFamily: Arial
    fontWeight: 400
rounded:
  md: 0px
slides:
  company: Городские линии
  confidentiality: Решение правления  /  Конфиденциально
  chartPalette: ["#24764A", "#7D8C96", "#C27A1A"]
  rules:
    maxBullets: 5
    maxWordsPerSlide: 70
    maxTitleChars: 60
    requireSources: true
    requireNotes: true
---

# Городские линии

Учебный пример: организация и все данные вымышлены.

## Характер

Спокойный деловой обзор для правления. Зелёный — цвет электротранспорта и экономии. Им выделяем ключевые данные и рекомендуемый вариант. Серый — для сравнения, янтарный — для третьей серии и предупреждений.

## Цвет

| Роль | Токен | Где |
|---|---|---|
| Акцент | `primary` #24764A | надзаголовки, ключевая серия, маркеры |
| Фон титула и финала | `inverse` #0E2A1E | только титул и финал |
| Заголовки | `ink` #10251B | заголовки слайдов |
| Текст | `text` #24352C | основной текст |
| Подписи | `text-muted` #55675D | источники, оси, пояснения |
| Подложка | `canvas-soft` #EBF3EE | колонки, карточки, блок вывода |

## Тон

Простые полные предложения, действующее лицо названо. Деньги — в «млн руб.» и «млрд руб.» на всех слайдах. Расчёты отделяем от фактов: прогнозы и оценки помечаем словами «оценка», «прогноз», «по данным поставщика».
