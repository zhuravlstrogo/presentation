# Палитры для своей DESIGN.md

Если корпоративного шаблона нет, возьмите палитру под тему колоды и соберите из неё `DESIGN.md` по шаблону ниже. Палитру можно подправить под материал, но сохраните роли цветов и контраст.

## Роли цветов

| Токен | Роль |
|---|---|
| `primary` | основной цвет темы: надзаголовки, маркеры, ключевая серия графика, акцентная колонка |
| `inverse` | тёмный фон титула и финала (только этих двух слайдов) |
| `ink` | заголовки |
| `text` | основной текст |
| `text-muted` | подписи, источники, оси |
| `canvas` | фон слайда (светлый) |
| `canvas-soft` | подложка колонок, карточек, блока вывода |
| `hairline` | линии и разделители |
| `chartPalette` | 3 цвета графиков: ключевая серия, сравнение, третья серия или предупреждение |

Правила:
- Один цвет доминирует. Остальные — для сравнения, а не для украшения.
- Красный — только для негатива. Янтарный — третья серия графика или предупреждение.
- Контраст текста к фону — не меньше 4,5:1, линий графика к фону — не меньше 3:1. Все палитры ниже проверены: `text`, `ink`, `text-muted`, `primary` на `canvas` и `canvas-soft`, белый на `inverse` и `primary`.

## Шаблон DESIGN.md

```yaml
---
version: "DESIGN.md"
name: <название организации или проекта>
description: <тип документа и аудитория>
colors:            # вставьте блок colors выбранной палитры
  primary: "#..."
  ...
typography:
  display: {fontFamily: Arial, fontWeight: 700}
  heading: {fontFamily: Arial, fontWeight: 700}
  body: {fontFamily: Arial, fontWeight: 400}
rounded:
  md: 0px
slides:
  company: <реальное название организации или проекта, не COMPANY>
  confidentiality: <тип документа / уточнение, например «Обзор для правления / Регион»>
  chartPalette: ["#...", "#...", "#..."]
  rules: {maxBullets: 5, maxWordsPerSlide: 70, maxTitleChars: 60, requireSources: true, requireNotes: true}
---
# <Название>
2–4 предложения: характер, чем выделяем главное, как помечаем прогнозы и оценки, в каких единицах деньги.
```

Шрифт — Arial: он есть в Office на любой машине, а превью рендерится с теми же ширинами (Liberation Sans).

## Палитры

### 1. Финансы, банки, инвестиции
Тёмно-синий и приглушённое золото: надёжность без пафоса.
```yaml
colors:
  primary: "#1B4F8C"
  on-primary: "#FFFFFF"
  inverse: "#0B1E36"
  ink: "#0D1B2A"
  text: "#26323F"
  text-muted: "#566574"
  canvas: "#FFFFFF"
  canvas-soft: "#EEF3F8"
  hairline: "#CCD7E3"
chartPalette: ["#1B4F8C", "#7A8DA3", "#A87A24"]
```

### 2. Промышленность, добыча, металлургия
Бронза и графит: металл, тяжёлая техника.
```yaml
colors:
  primary: "#8A4B22"
  on-primary: "#FFFFFF"
  inverse: "#221D1A"
  ink: "#1F1A17"
  text: "#33302D"
  text-muted: "#625B55"
  canvas: "#FFFFFF"
  canvas-soft: "#F4EFEA"
  hairline: "#DDD2C8"
chartPalette: ["#8A4B22", "#5E6E7B", "#A98326"]
```

### 3. Энергетика, сети, нефть и газ
Тёмное золото и стальной синий: энергия и инфраструктура.
```yaml
colors:
  primary: "#8F5F00"
  on-primary: "#FFFFFF"
  inverse: "#14202E"
  ink: "#121C27"
  text: "#2A3440"
  text-muted: "#5A6673"
  canvas: "#FFFFFF"
  canvas-soft: "#F6F1E6"
  hairline: "#E2D6BE"
chartPalette: ["#8F5F00", "#2F6690", "#7D8A96"]
```

### 4. Медицина, фармацевтика, здравоохранение
Глубокий циан и мягкий коралл: чистота и забота.
```yaml
colors:
  primary: "#00708A"
  on-primary: "#FFFFFF"
  inverse: "#0B2733"
  ink: "#0D2530"
  text: "#24363F"
  text-muted: "#546770"
  canvas: "#FFFFFF"
  canvas-soft: "#EAF4F6"
  hairline: "#C7DDE2"
chartPalette: ["#00708A", "#7C8F99", "#C0583E"]
```

### 5. ИТ, цифровые продукты, телеком
Индиго и бирюза: технологии без неона.
```yaml
colors:
  primary: "#4338CA"
  on-primary: "#FFFFFF"
  inverse: "#17153A"
  ink: "#16152B"
  text: "#2D2B40"
  text-muted: "#5D5B72"
  canvas: "#FFFFFF"
  canvas-soft: "#F0EFFA"
  hairline: "#D6D3EE"
chartPalette: ["#4338CA", "#0E8696", "#C9741F"]
```

### 6. Госсектор, муниципалитеты, регулирование
Государственный синий и сдержанный красный.
```yaml
colors:
  primary: "#2B4C7E"
  on-primary: "#FFFFFF"
  inverse: "#13233B"
  ink: "#13213A"
  text: "#2A3443"
  text-muted: "#5A6575"
  canvas: "#FFFFFF"
  canvas-soft: "#EFF2F6"
  hairline: "#D0D7E1"
chartPalette: ["#2B4C7E", "#8391A3", "#A8323A"]
```

### 7. Ритейл, потребительский рынок, e-commerce
Малиновый и синий: энергично, но по-деловому.
```yaml
colors:
  primary: "#A8233A"
  on-primary: "#FFFFFF"
  inverse: "#2B1117"
  ink: "#241317"
  text: "#3A2B2F"
  text-muted: "#6B5A5F"
  canvas: "#FFFFFF"
  canvas-soft: "#FAEFF1"
  hairline: "#EBCDD3"
chartPalette: ["#A8233A", "#3D6A8A", "#B7842A"]
```

### 8. Транспорт, логистика, склады
Сигнальный оранжевый и тёмный асфальт.
```yaml
colors:
  primary: "#B43D0B"
  on-primary: "#FFFFFF"
  inverse: "#1B2430"
  ink: "#18202A"
  text: "#2C343E"
  text-muted: "#5B6570"
  canvas: "#FFFFFF"
  canvas-soft: "#FBF1EB"
  hairline: "#EBD3C5"
chartPalette: ["#B43D0B", "#35607F", "#83919D"]
```

### 9. Образование, наука, исследования
Академический фиолетовый и морская волна.
```yaml
colors:
  primary: "#5B3A9B"
  on-primary: "#FFFFFF"
  inverse: "#1E1433"
  ink: "#1D1530"
  text: "#2F2A3B"
  text-muted: "#5F586E"
  canvas: "#FFFFFF"
  canvas-soft: "#F3F0F9"
  hairline: "#D9D1EA"
chartPalette: ["#5B3A9B", "#24807F", "#C47F22"]
```

### 10. Экология, устойчивое развитие, электротранспорт
Зелёный и серый: экономия ресурсов, спокойствие.
```yaml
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
chartPalette: ["#24764A", "#7D8C96", "#C27A1A"]
```

### 11. Строительство, девелопмент, недвижимость
Сланцевый серо-синий и терракота.
```yaml
colors:
  primary: "#34495E"
  on-primary: "#FFFFFF"
  inverse: "#1A242D"
  ink: "#18212A"
  text: "#2C3640"
  text-muted: "#5C6772"
  canvas: "#FFFFFF"
  canvas-soft: "#F0F3F5"
  hairline: "#D3DAE0"
chartPalette: ["#34495E", "#C2621E", "#7E8E9B"]
```

### 12. Агропром, пищевая промышленность
Оливковый и пшеничный.
```yaml
colors:
  primary: "#557219"
  on-primary: "#FFFFFF"
  inverse: "#1E2610"
  ink: "#1C2412"
  text: "#313A26"
  text-muted: "#5F6852"
  canvas: "#FFFFFF"
  canvas-soft: "#F2F5EA"
  hairline: "#D8E0C6"
chartPalette: ["#557219", "#A97B22", "#4E7A8C"]
```
