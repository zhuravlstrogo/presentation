"""Агентный харнес deckforge v2: модель сама пишет deck.json, проверяет, смотрит рендер и правит.

llm.py      клиент шлюза LiteLLM (messages / responses / chat) с одним форматом истории
backend.py  тонкая прослойка к проверкам, рендеру и сборке deckforge
tools.py    инструменты модели (write_plan, write_design, write_deck, edit_slides, render, read_source, finish)
review.py   независимые рецензенты (визуальный и содержательный) в свежем контексте
loop.py     агентный цикл, журналы и отчёт
"""
