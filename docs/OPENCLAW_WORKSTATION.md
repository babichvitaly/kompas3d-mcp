# Установка KOMPAS-3D MCP для сотрудника (Windows + OpenClaw)

Этот документ описывает безопасное развёртывание `kompas3d-mcp` (`0.2.0.dev7`) на рабочей Windows-машине конструктора с жёсткими границами по файлам, инструментам и расходу токенов.

## 1. Установка в один шаг (PowerShell)

Скопируйте `dist/kompas3d_mcp-0.2.0.dev7-py3-none-any.whl` и папку `workstation/` на машину сотрудника и выполните в PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\workstation\setup-workstation.ps1 `
    -WorkspaceRoot "C:\Work\KOMPAS_Projects" `
    -Profile eskd `
    -MaxCalls 150 `
    -MaxPreviewPx 1024
```

Скрипт:
- проверит наличие КОМПАС-3D SDK и библиотеки «Стандартные изделия / ПОЛИНОМ»;
- создаст изолированное окружение `C:\Work\KOMPAS_Agent\.venv`;
- создаст политику безопасности `C:\Work\KOMPAS_Agent\workstation-policy.json`;
- сгенерирует готовый конфиг `C:\Work\KOMPAS_Agent\openclaw-kompas-mcp.json`.

## 2. Что ограничивает `workstation-policy.json`

| Параметр | Значение по умолчанию | Зачем нужен |
|---|---|---|
| `profile` | `"eskd"` | Оставляет только ~28 конструкторских тулов вместо 55+ (экономия токенов и меньше ошибок tool-calling) |
| `workspace_roots` | `["C:\\Work\\KOMPAS_Projects"]` | Физически запрещает читать и сохранять файлы за пределами рабочей папки |
| `disable_escape_hatch` | `true` | Полностью отключает `api_invoke`, `api_batch`, `api_cast` (прямой COM-доступ) |
| `allow_overwrite` | `false` | Запрещает перезаписывать существующие файлы без явного разрешения |
| `max_calls_per_session` | `150` | Жёсткий потолок числа вызовов за сессию |
| `max_consecutive_same_errors` | `3` | Авто-стоп при зацикливании на одной ошибке |
| `max_preview_px` | `1024` | Ограничивает размер PNG-рендеров для экономии Vision-токенов |

## 3. Подключение в OpenClaw

1. Вставьте содержимое `C:\Work\KOMPAS_Agent\openclaw-kompas-mcp.json` в конфигурацию MCP-серверов OpenClaw.
2. Подключите скилл `skills/kompas-openclaw-constructor/SKILL.md` в workspace OpenClaw.
3. Рекомендуемая модель в OpenClaw:
   - **Основная:** `Claude Sonnet 4.6 / 4.5` (лучший multi-step tool calling + сильный Vision).
   - **Альтернатива (большие PDF/фото):** `Gemini 2.5 Pro / Gemini 3 Pro`.
   - **Сложные сборки/аудит:** `Claude Opus 4.6` (включать точечно).
