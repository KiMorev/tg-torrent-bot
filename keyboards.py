"""Telegram InlineKeyboard builders and shared callback-data constants.

All keyboard functions are stateless — they depend only on their arguments.
`_task_keyboard` accepts an explicit `show_trackers` flag instead of reading
state directly, keeping this module free of project-level dependencies.
"""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from formatters import _extract_series_base_query, _short_title, _tracker_abbr

# ---------------------------------------------------------------------------
# Callback prefixes & scope constants
# ---------------------------------------------------------------------------

TASK_CALLBACK_PREFIX = "task"
ACCESS_CALLBACK_PREFIX = "access"
ADMIN_CALLBACK_PREFIX = "admin"
SEARCH_CALLBACK_PREFIX = "srch"
JACKETT_SELECT_PREFIX = "jk"  # used inside srch: namespace
SUB_CALLBACK_PREFIX = "sub"
YOUTUBE_CALLBACK_PREFIX = "yt"

TASK_LIST_SCOPE_ALL = "all"
TASK_LIST_SCOPE_MY = "mine"
TASK_LIST_SCOPE_DEFAULT = "default"
TASK_LIST_PAGE_SIZE = 10

BUTTON_CLOSE = "✖️ Закрыть"
BUTTON_CANCEL = "❌ Отмена"
BUTTON_BACK = "⬅️ Назад"
BUTTON_REFRESH = "🔄 Обновить"
BUTTON_RETRY = "🔄 Попробовать снова"
BUTTON_SHOW_TASK = "📋 Показать задачу"
BUTTON_DOWNLOAD_LIST = "📚 К списку загрузок"

# ---------------------------------------------------------------------------
# Search-specific constants
# ---------------------------------------------------------------------------

_SRCH_QUALITY_OPTIONS: list[tuple[str, str]] = [
    ("🎬 4K", "4K"),
    ("📺 1080p", "1080p"),
    ("📺 720p", "720p"),
    ("🔍 Любое", "any"),
]
_SRCH_DEFAULT_SETTINGS: dict = {"quality": "4K", "audio": False, "subs": False}
SEARCH_INTENT_SERIES_MASTER = "series_master"

# ---------------------------------------------------------------------------
# Callback-data helpers
# ---------------------------------------------------------------------------


def _task_callback(action: str, task_id: str) -> str:
    return f"{TASK_CALLBACK_PREFIX}:{action}:{task_id}"


def _access_callback(action: str, chat_id: int) -> str:
    return f"{ACCESS_CALLBACK_PREFIX}:{action}:{chat_id}"


def _admin_callback(action: str) -> str:
    return f"{ADMIN_CALLBACK_PREFIX}:{action}"


# ---------------------------------------------------------------------------
# Pure helpers used by keyboard builders
# ---------------------------------------------------------------------------


def _finished_task_ids(tasks: list[dict]) -> list[str]:
    return [
        task["id"]
        for task in tasks
        if task.get("id") and (task.get("status") or "").lower() == "finished"
    ]


# ---------------------------------------------------------------------------
# Keyboard builders
# ---------------------------------------------------------------------------


def _access_approval_keyboard(chat_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "✅ Разрешить",
                    callback_data=_access_callback("approve", chat_id),
                    style="success",
                ),
                InlineKeyboardButton(
                    "🚫 Отклонить",
                    callback_data=_access_callback("deny", chat_id),
                    style="danger",
                ),
            ]
        ]
    )


def _download_list_keyboard(scope: str = TASK_LIST_SCOPE_DEFAULT) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(BUTTON_DOWNLOAD_LIST, callback_data=_task_callback("list", scope))],
            [InlineKeyboardButton(BUTTON_CLOSE, callback_data=_task_callback("close", ""))],
        ]
    )


def _task_error_keyboard(
    *,
    retry_callback: str | None = None,
    list_scope: str | None = None,
) -> InlineKeyboardMarkup:
    """Keyboard for task-flow error screens so they never become dead ends."""
    rows: list[list[InlineKeyboardButton]] = []
    if retry_callback:
        rows.append([
            InlineKeyboardButton(BUTTON_RETRY, callback_data=retry_callback, style="primary")
        ])
    if list_scope:
        rows.append([
            InlineKeyboardButton(
                BUTTON_DOWNLOAD_LIST,
                callback_data=_task_callback("list", list_scope),
            )
        ])
    rows.append([InlineKeyboardButton(BUTTON_CLOSE, callback_data=_task_callback("close", ""))])
    return InlineKeyboardMarkup(rows)


def _youtube_disabled_keyboard(url: str | None = None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if url:
        rows.append([InlineKeyboardButton("Открыть YouTube", url=url)])
    rows.append([InlineKeyboardButton(BUTTON_CLOSE, callback_data=_task_callback("close", ""))])
    return InlineKeyboardMarkup(rows)


def _youtube_preview_keyboard(
    token: str,
    qualities: list[tuple[int, str]],
    *,
    url: str | None = None,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    quality_buttons = [
        InlineKeyboardButton(
            label,
            callback_data=f"{YOUTUBE_CALLBACK_PREFIX}:dl:{token}:{height}",
            style="success",
        )
        for height, label in qualities
    ]
    for index in range(0, len(quality_buttons), 2):
        rows.append(quality_buttons[index:index + 2])
    if url:
        rows.append([InlineKeyboardButton("Открыть YouTube", url=url)])
    rows.append([InlineKeyboardButton(BUTTON_CLOSE, callback_data=_task_callback("close", ""))])
    return InlineKeyboardMarkup(rows)


def _youtube_close_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(BUTTON_DOWNLOAD_LIST, callback_data=_task_callback("list", TASK_LIST_SCOPE_DEFAULT))],
        [InlineKeyboardButton(BUTTON_CLOSE, callback_data=_task_callback("close", ""))],
    ])


def _youtube_plex_keyboard(plex_url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("▶️ Смотреть в Plex", url=plex_url, style="success")],
        [InlineKeyboardButton(BUTTON_DOWNLOAD_LIST, callback_data=_task_callback("list", TASK_LIST_SCOPE_DEFAULT))],
        [InlineKeyboardButton(BUTTON_CLOSE, callback_data=_task_callback("close", ""))],
    ])


def _youtube_failed_keyboard(task_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "🔄 Повторить",
            callback_data=_task_callback("retry_youtube", task_id),
            style="primary",
        )],
        [InlineKeyboardButton(BUTTON_DOWNLOAD_LIST, callback_data=_task_callback("list", TASK_LIST_SCOPE_DEFAULT))],
        [InlineKeyboardButton(BUTTON_CLOSE, callback_data=_task_callback("close", ""))],
    ])


def _youtube_duplicate_keyboard(
    *,
    plex_url: str = "",
    retry_task_id: str = "",
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if plex_url:
        rows.append([InlineKeyboardButton("▶️ Смотреть в Plex", url=plex_url, style="success")])
    if retry_task_id:
        rows.append([InlineKeyboardButton(
            "🔄 Повторить",
            callback_data=_task_callback("retry_youtube", retry_task_id),
            style="primary",
        )])
    rows.append([InlineKeyboardButton(BUTTON_DOWNLOAD_LIST, callback_data=_task_callback("list", TASK_LIST_SCOPE_DEFAULT))])
    rows.append([InlineKeyboardButton(BUTTON_CLOSE, callback_data=_task_callback("close", ""))])
    return InlineKeyboardMarkup(rows)


def _admin_panel_keyboard(
    *,
    show_plex_unmatched: bool = False,
    plex_unmatched_count: int = 0,
    plex_unmatched_notify_enabled: bool = False,
    stuck_notifications_count: int = 0,
) -> InlineKeyboardMarkup:
    """Build the admin panel keyboard.

    ``show_plex_unmatched`` toggles the visibility of the Plex-unmatched
    radar row (only meaningful when PLEX_ENABLED). The toggle button label
    reflects ``plex_unmatched_notify_enabled``.

    ``stuck_notifications_count`` — if >0, surfaces a «Сбросить счётчики (N)»
    button. Hidden when 0 to avoid clutter; the admin sees the count in the
    status text either way and only needs the action when something's stuck.
    """
    rows = [
        [
            InlineKeyboardButton(
                BUTTON_REFRESH,
                callback_data=_admin_callback("home"),
                style="primary",
            ),
            InlineKeyboardButton("🧭 Диагностика", callback_data=_admin_callback("diagnostics")),
        ],
        [
            InlineKeyboardButton("👥 Пользователи", callback_data=f"{ACCESS_CALLBACK_PREFIX}:users_refresh"),
            InlineKeyboardButton("📋 Загрузки", callback_data=_task_callback("list", TASK_LIST_SCOPE_ALL)),
        ],
        [
            InlineKeyboardButton("🔔 Подписки", callback_data=_admin_callback("subscriptions")),
        ],
        [
            InlineKeyboardButton("📣 Рассылка", callback_data=_admin_callback("broadcast")),
        ],
        [
            # Two movie-related drill-downs share a row to save vertical space on
            # mobile. «🎬 Новинки» opens the discovery-status screen (filters,
            # sources, KP cache management); «🎬 Трекеры новинок» opens the
            # tracker enable/disable picker for movie ranking.
            InlineKeyboardButton("🎬 Новинки", callback_data=_admin_callback("movie_status")),
            InlineKeyboardButton("🎬 Трекеры новинок", callback_data=_admin_callback("movie_trackers")),
        ],
    ]

    if show_plex_unmatched:
        list_label = f"📋 Plex: без матча ({plex_unmatched_count})"
        toggle_label = (
            "🔔 Подписка: вкл"
            if plex_unmatched_notify_enabled
            else "🔕 Подписка: выкл"
        )
        rows.append([
            InlineKeyboardButton(list_label, callback_data=_admin_callback("plex_unmatched")),
            InlineKeyboardButton(toggle_label, callback_data=_admin_callback("plex_unmatched_toggle")),
        ])

    if stuck_notifications_count > 0:
        rows.append([InlineKeyboardButton(
            f"🔄 Сбросить счётчики ({stuck_notifications_count})",
            callback_data=_admin_callback("reset_notify_failures"),
            style="primary",
        )])

    rows.append([InlineKeyboardButton(BUTTON_CLOSE, callback_data=_admin_callback("close"))])
    return InlineKeyboardMarkup(rows)


def _admin_broadcast_templates_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✨ Новая функция", callback_data=_admin_callback("broadcast_tpl:feature"))],
        [InlineKeyboardButton("🛠 Технические работы", callback_data=_admin_callback("broadcast_tpl:maintenance"))],
        [InlineKeyboardButton("⚠️ Временная проблема", callback_data=_admin_callback("broadcast_tpl:incident"))],
        [InlineKeyboardButton("✅ Работа восстановлена", callback_data=_admin_callback("broadcast_tpl:recovery"))],
        [
            InlineKeyboardButton(BUTTON_BACK, callback_data=_admin_callback("home")),
            InlineKeyboardButton(BUTTON_CLOSE, callback_data=_admin_callback("close")),
        ],
    ])


def _admin_broadcast_input_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(BUTTON_BACK, callback_data=_admin_callback("broadcast")),
            InlineKeyboardButton(BUTTON_CLOSE, callback_data=_admin_callback("close")),
        ],
    ])


def _admin_broadcast_confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "✅ Отправить",
            callback_data=_admin_callback("broadcast_send"),
            style="success",
        )],
        [
            InlineKeyboardButton("✏️ Изменить текст", callback_data=_admin_callback("broadcast_edit")),
            InlineKeyboardButton(BUTTON_BACK, callback_data=_admin_callback("broadcast")),
        ],
        [InlineKeyboardButton(BUTTON_CLOSE, callback_data=_admin_callback("close"))],
    ])


def _admin_movie_status_keyboard(*, show_kp_buttons: bool) -> InlineKeyboardMarkup:
    """Drill-down keyboard for «🎬 Новинки» admin screen.

    ``show_kp_buttons`` toggles visibility of the KP cache management buttons
    (force-refresh / clear) — they're meaningful only when KINOPOISK_API_KEY
    is configured. Hidden when KP is disabled, keeping the screen to a single
    «⬅️ Назад» / «✖️ Закрыть» row.
    """
    rows: list[list[InlineKeyboardButton]] = []
    if show_kp_buttons:
        rows.append([
            InlineKeyboardButton(
                "🔄 Обновить KP кэш",
                callback_data=_admin_callback("force_kp_refresh"),
                style="primary",
            ),
            InlineKeyboardButton("🗑 Очистить KP кеш", callback_data=_admin_callback("clear_kp_cache")),
        ])
    rows.append([
        InlineKeyboardButton(BUTTON_BACK, callback_data=_admin_callback("home")),
        InlineKeyboardButton(BUTTON_CLOSE, callback_data=_admin_callback("close")),
    ])
    return InlineKeyboardMarkup(rows)


def _admin_kp_cache_confirm_keyboard() -> InlineKeyboardMarkup:
    """Confirmation dialog before clearing the KP results cache."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "✅ Да, очистить",
                    callback_data=_admin_callback("confirm_clear_kp_cache"),
                    style="danger",
                ),
                InlineKeyboardButton(BUTTON_BACK, callback_data=_admin_callback("home")),
            ],
            [InlineKeyboardButton(BUTTON_CLOSE, callback_data=_admin_callback("close"))],
        ]
    )


def _admin_kp_cache_cleared_keyboard() -> InlineKeyboardMarkup:
    """Shown after the KP cache has been successfully cleared."""
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("⬅️ Админ-панель", callback_data=_admin_callback("home"))],
            [InlineKeyboardButton(BUTTON_CLOSE, callback_data=_admin_callback("close"))],
        ]
    )


def _admin_kp_force_refresh_keyboard(can_full: bool) -> InlineKeyboardMarkup:
    """Budget info screen: offers full (one-run) or gradual KP cache refresh."""
    rows = []
    if can_full:
        rows.append([
            InlineKeyboardButton(
                "✅ Обновить за один прогон",
                callback_data=_admin_callback("confirm_force_kp_refresh_full"),
                style="primary",
            )
        ])
    rows.append([
        InlineKeyboardButton(
            "🔄 Обновлять постепенно",
            callback_data=_admin_callback("confirm_force_kp_refresh_gradual"),
            style="primary",
        )
    ])
    rows.append([
        InlineKeyboardButton(BUTTON_BACK, callback_data=_admin_callback("home")),
        InlineKeyboardButton(BUTTON_CLOSE, callback_data=_admin_callback("close")),
    ])
    return InlineKeyboardMarkup(rows)


def _admin_diagnostics_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🧲 Загрузки", callback_data=_admin_callback("diag_downloads")),
                InlineKeyboardButton("🌐 Jackett", callback_data=_admin_callback("diag_jackett")),
            ],
            [
                InlineKeyboardButton("➕ Трекеры", callback_data=_admin_callback("diag_trackers")),
                InlineKeyboardButton("🎬 Plex", callback_data=_admin_callback("diag_plex")),
            ],
            [
                InlineKeyboardButton("▶️ YouTube", callback_data=_admin_callback("diag_youtube")),
                InlineKeyboardButton("🤖 GPT / Voice", callback_data=_admin_callback("diag_ai")),
            ],
            [
                InlineKeyboardButton(
                    "🔄 Проверить снова",
                    callback_data=_admin_callback("diagnostics"),
                    style="primary",
                ),
                InlineKeyboardButton("⬅️ Админ-панель", callback_data=_admin_callback("home")),
            ],
            [InlineKeyboardButton(BUTTON_CLOSE, callback_data=_admin_callback("close"))],
        ]
    )


def _admin_diagnostics_detail_keyboard(section: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            *([[InlineKeyboardButton(
                "🔁 Перепроверить проблемные индексеры",
                callback_data=_admin_callback("guardian_retry"),
            )]] if section == "jackett" else []),
            [InlineKeyboardButton(
                "🔄 Проверить снова",
                callback_data=_admin_callback(f"diag_refresh:{section}"),
                style="primary",
            )],
            [
                InlineKeyboardButton(BUTTON_BACK, callback_data=_admin_callback("diagnostics_back")),
                InlineKeyboardButton(BUTTON_CLOSE, callback_data=_admin_callback("close")),
            ],
        ]
    )


def _tasks_keyboard(
    tasks: list[dict],
    scope: str = TASK_LIST_SCOPE_ALL,
    is_admin: bool = False,
    page: int = 0,
) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(
        BUTTON_REFRESH,
        callback_data=_task_callback("list", scope),
        style="primary",
    )]]
    if is_admin:
        if scope == TASK_LIST_SCOPE_ALL:
            rows[0].append(
                InlineKeyboardButton(
                    "🙋 Мои загрузки", callback_data=_task_callback("list", TASK_LIST_SCOPE_MY)
                )
            )
        else:
            rows[0].append(
                InlineKeyboardButton(
                    "🌐 Все загрузки", callback_data=_task_callback("list", TASK_LIST_SCOPE_ALL)
                )
            )

    total_pages = max(1, (len(tasks) + TASK_LIST_PAGE_SIZE - 1) // TASK_LIST_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    start = page * TASK_LIST_PAGE_SIZE
    visible_tasks = tasks[start : start + TASK_LIST_PAGE_SIZE]

    for index, task in enumerate(visible_tasks, start=start + 1):
        task_id = task.get("id")
        if not task_id:
            continue
        source_icon = "▶️ " if (task.get("type") or "").lower() == "youtube" else ""

        rows.append(
            [
                InlineKeyboardButton(
                    f"🔎 {index}. {source_icon}{_short_title(task)}",
                    callback_data=_task_callback("info", task_id),
                )
            ]
        )

    if total_pages > 1:
        nav_row = []
        if page > 0:
            nav_row.append(
                InlineKeyboardButton("◀ Назад", callback_data=_task_callback("page_prev", scope))
            )
        nav_row.append(
            InlineKeyboardButton(
                f"{page + 1}/{total_pages}", callback_data=_task_callback("list", scope)
            )
        )
        if page < total_pages - 1:
            nav_row.append(
                InlineKeyboardButton("Вперёд ▶", callback_data=_task_callback("page_next", scope))
            )
        rows.append(nav_row)

    deletable_tasks = [
        task for task in tasks
        if (task.get("type") or "").lower() != "youtube"
    ]
    if _finished_task_ids(deletable_tasks):
        rows.append(
            [
                InlineKeyboardButton(
                    "🧹 Удалить завершенные",
                    callback_data=_task_callback("delete_finished_ask", scope),
                )
            ]
        )

    youtube_tasks = [
        task for task in tasks
        if (task.get("type") or "").lower() == "youtube"
        and (task.get("status") or "").lower() in {"finished", "error"}
    ]
    if youtube_tasks:
        rows.append(
            [
                InlineKeyboardButton(
                    "🧹 Удалить все YouTube-ролики",
                    callback_data=_task_callback("delete_youtube_all_ask", scope),
                )
            ]
        )

    rows.append([InlineKeyboardButton(BUTTON_CLOSE, callback_data=_task_callback("close", ""))])
    return InlineKeyboardMarkup(rows)


def _task_keyboard(
    task_id: str,
    status: str = "",
    task_type: str = "",
    *,
    show_trackers: bool = False,
    show_normalization: bool = False,
) -> InlineKeyboardMarkup:
    status = status.lower()
    rows = [[InlineKeyboardButton(
        "🔄 Обновить статус",
        callback_data=_task_callback("info", task_id),
        style="primary",
    )]]

    if (task_type or "").lower() == "youtube":
        if status == "error":
            rows.append(
                [InlineKeyboardButton(
                    "🔄 Повторить",
                    callback_data=_task_callback("retry_youtube", task_id),
                    style="primary",
                )]
            )
        if status in {"finished", "error"}:
            rows.append(
                [InlineKeyboardButton("🗑️ Удалить ролик", callback_data=_task_callback("delete_youtube_ask", task_id))]
            )
        rows.append(
            [InlineKeyboardButton(BUTTON_DOWNLOAD_LIST, callback_data=_task_callback("list", TASK_LIST_SCOPE_DEFAULT))]
        )
        rows.append([InlineKeyboardButton(BUTTON_CLOSE, callback_data=_task_callback("close", ""))])
        return InlineKeyboardMarkup(rows)

    if status in {"downloading", "seeding", "finishing", "hash_checking"}:
        rows[0].append(
            InlineKeyboardButton("⏸️ Пауза", callback_data=_task_callback("pause", task_id))
        )
    elif status not in {"finished"}:
        rows[0].append(
            InlineKeyboardButton(
                "▶️ Запустить",
                callback_data=_task_callback("resume", task_id),
                style="success",
            )
        )

    if show_trackers:
        rows.append(
            [InlineKeyboardButton("➕ Добавить трекеры", callback_data=_task_callback("trackers", task_id))]
        )

    if show_normalization:
        rows.append(
            [InlineKeyboardButton("🛠 Переименовать для Plex", callback_data=_task_callback("norm_open", task_id))]
        )

    rows.append(
        [InlineKeyboardButton("🗑️ Удалить", callback_data=_task_callback("delete_ask", task_id))]
    )
    rows.append(
        [InlineKeyboardButton(BUTTON_DOWNLOAD_LIST, callback_data=_task_callback("list", task_id))]
    )
    rows.append(
        [InlineKeyboardButton(BUTTON_CLOSE, callback_data=_task_callback("close", ""))]
    )

    return InlineKeyboardMarkup(rows)


def _plex_confirm_keyboard(*, show_upgrade: bool = False) -> InlineKeyboardMarkup:
    """Keyboard for the Plex pre-download duplicate warning dialog.

    When ``show_upgrade=True`` (R.2: only set for ``action=offer_upgrade``),
    an explicit replacement button is added above the duplicate-download
    one. Mapping:
      • «🔼 Заменить версией получше» → plex:upgrade — pending entry
        carries the old season's rating_key for future removal.
      • «⬇️ Скачать всё равно» → plex:confirm — keeps both copies.
      • «❌ Отмена» → plex:cancel.
    """
    rows: list[list[InlineKeyboardButton]] = []
    if show_upgrade:
        rows.append([
            InlineKeyboardButton("🔼 Заменить версией получше",
                                 callback_data="plex:upgrade",
                                 style="success"),
        ])
        rows.append([
            InlineKeyboardButton(
                "⬇️ Скачать дубликатом",
                callback_data="plex:confirm",
                style="success",
            ),
            InlineKeyboardButton("❌ Отмена", callback_data="plex:cancel"),
        ])
    else:
        rows.append([
            InlineKeyboardButton(
                "⬇️ Скачать всё равно",
                callback_data="plex:confirm",
                style="success",
            ),
            InlineKeyboardButton("❌ Отмена", callback_data="plex:cancel"),
        ])
    return InlineKeyboardMarkup(rows)


def _final_notification_keyboard(
    task_id: str,
    *,
    show_plex: bool = False,
    plex_url: str = "https://app.plex.tv/desktop",
) -> InlineKeyboardMarkup:
    """Final notification keyboard for a completed task.

    The default ``plex_url`` is the Plex Universal Link
    (``https://app.plex.tv/desktop``) — iOS/Android Plex apps intercept it via
    Universal Links / Intent filters, on desktop it opens Plex Web. We can't
    use the ``plex://`` scheme because Telegram rejects it in inline-button
    URLs since 2026 (BadRequest "unsupported url protocol").
    """
    rows = []
    if show_plex:
        rows.append([InlineKeyboardButton("▶️ Смотреть в Plex", url=plex_url, style="success")])
    else:
        rows.append([InlineKeyboardButton(BUTTON_SHOW_TASK, callback_data=_task_callback("info", task_id))])
    rows.append([InlineKeyboardButton(BUTTON_CLOSE, callback_data=_task_callback("close", ""))])
    return InlineKeyboardMarkup(rows)


def _download_added_keyboard(
    task_id: str | None,
    *,
    can_show_other_season: bool = False,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if can_show_other_season and task_id:
        rows.append([InlineKeyboardButton(
            "🔎 Другой сезон",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:series_base",
        )])
    if task_id:
        rows.append([InlineKeyboardButton(
            BUTTON_SHOW_TASK,
            callback_data=_task_callback("info", task_id),
        )])
    rows.append([InlineKeyboardButton(
        BUTTON_DOWNLOAD_LIST,
        callback_data=_task_callback("list", task_id or TASK_LIST_SCOPE_DEFAULT),
    )])
    rows.append([InlineKeyboardButton(BUTTON_CLOSE, callback_data=_task_callback("close", ""))])
    return InlineKeyboardMarkup(rows)


def _new_task_keyboard(task_id: str) -> InlineKeyboardMarkup:
    return _download_added_keyboard(task_id)


def _task_reply_markup(task_id: str | None) -> InlineKeyboardMarkup:
    return _download_added_keyboard(task_id or None)


def _delete_confirm_keyboard(task_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(
                "🗑️ Да, удалить",
                callback_data=_task_callback("delete", task_id),
                style="danger",
            )],
            [InlineKeyboardButton("↩️ Назад", callback_data=_task_callback("info", task_id))],
        ]
    )


def _delete_finished_confirm_keyboard(scope: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "🧹 Да, удалить завершенные",
                    callback_data=_task_callback("delete_finished", scope),
                    style="danger",
                )
            ],
            [
                InlineKeyboardButton(
                    "↩️ К списку загрузок", callback_data=_task_callback("list", scope)
                )
            ],
        ]
    )


def _delete_youtube_confirm_keyboard(task_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(
                "🗑️ Да, удалить ролик",
                callback_data=_task_callback("delete_youtube", task_id),
                style="danger",
            )],
            [InlineKeyboardButton("↩️ Назад", callback_data=_task_callback("info", task_id))],
        ]
    )


def _delete_youtube_all_confirm_keyboard(scope: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "🧹 Да, удалить YouTube-ролики",
                    callback_data=_task_callback("delete_youtube_all", scope),
                    style="danger",
                )
            ],
            [
                InlineKeyboardButton(
                    "↩️ К списку загрузок", callback_data=_task_callback("list", scope)
                )
            ],
        ]
    )


def _no_results_keyboard(
    *,
    has_quality: bool,
    jackett_can_expand: bool,
    show_switch_trackers: bool = False,
    suggestions: list[str] | None = None,
) -> InlineKeyboardMarkup:
    """Shown on a 'no results' dead-end. Offers to relax filters and retry.

    Conditional rows — buttons appear only when they have something to do:

    - ``has_quality``: the query carried a quality suffix (e.g. ' 1080p') over
      the bare ``srch_query`` — offer to drop it.
    - ``jackett_can_expand``: Jackett is configured AND ``srch_jackett_selected``
      is a strict subset of available indexers — offer to broaden.
    - Both flags True → also offer the combined retry.
    - ``show_switch_trackers``: offer the configured Jackett tracker picker.
    - ``suggestions``: optional GPT-generated «did you mean …» variations.
      Each becomes a button that re-runs the search with that text.

    Always ends with Cancel so the screen never dead-ends.
    """
    rows: list[list[InlineKeyboardButton]] = []
    # GPT suggestions go FIRST — they're the most likely fix for typos.
    for idx, suggestion in enumerate((suggestions or [])[:3]):
        if not suggestion:
            continue
        rows.append([InlineKeyboardButton(
            f"🔍 {suggestion}",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:didmean:{idx}",
        )])
    rows.append([InlineKeyboardButton(
        "🔄 Повторить поиск",
        callback_data=f"{SEARCH_CALLBACK_PREFIX}:retry",
        style="primary",
    )])
    if show_switch_trackers:
        rows.append([InlineKeyboardButton(
            "🔄 Сменить трекеры",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:switch_trackers",
        )])
    if has_quality:
        rows.append([InlineKeyboardButton(
            "🎞 Искать без качества",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:no_quality",
        )])
    if jackett_can_expand:
        rows.append([InlineKeyboardButton(
            "🌐 Искать на всех трекерах",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:expand_all_trackers",
        )])
    if has_quality and jackett_can_expand:
        rows.append([InlineKeyboardButton(
            "🎞🌐 Без качества + все трекеры",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:no_quality_all_trackers",
        )])
    rows.append([InlineKeyboardButton(
        "❌ Отмена", callback_data=f"{SEARCH_CALLBACK_PREFIX}:cancel",
    )])
    return InlineKeyboardMarkup(rows)


def _search_mode_label(intent: str | None = None) -> str:
    return "сериал целиком" if intent == SEARCH_INTENT_SERIES_MASTER else "одна раздача"


def _cluster_picker_keyboard(clusters: list[dict], *, total_count: int | None = None) -> InlineKeyboardMarkup:
    """Keyboard for the «which title?» picker shown when one search query
    returned releases spanning multiple distinct (title, year) tuples.

    Each cluster gets one row with content type, identity + release count.
    Final rows: «📋 Показать все» (skip filter) and «❌ Отмена».
    """
    rows: list[list[InlineKeyboardButton]] = []
    for idx, cluster in enumerate(clusters):
        year_str = f" ({cluster['year']})" if cluster.get("year") else ""
        icon = "📺" if cluster.get("kind") == "series" else "🎬"
        hint = cluster.get("plex_hint")
        if isinstance(hint, dict):
            action_icon = {
                "warn_same": "✅",
                "warn_better": "⚠️",
                "offer_upgrade": "🔼",
            }.get(str(hint.get("action") or ""))
            if action_icon:
                icon = action_icon
        season_label = str(cluster.get("season_label") or "").strip()
        if cluster.get("kind") == "series" and season_label:
            label = f"{icon} {season_label} · {cluster['title']}{year_str} · {cluster['count']} разд."
        else:
            label = f"{icon} {cluster['title']}{year_str} · {cluster['count']} разд."
        # Trim label if too long (Telegram limit ~64 chars)
        if len(label) > 60:
            label = label[:57] + "…"
        rows.append([InlineKeyboardButton(
            label,
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:cluster:{idx}",
        )])
    total = total_count if total_count is not None else sum(c["count"] for c in clusters)
    rows.append([InlineKeyboardButton(
        f"📋 Показать все {total} раздач",
        callback_data=f"{SEARCH_CALLBACK_PREFIX}:cluster:all",
    )])
    rows.append([InlineKeyboardButton(
        "❌ Отмена",
        callback_data=f"{SEARCH_CALLBACK_PREFIX}:cancel",
    )])
    return InlineKeyboardMarkup(rows)


def _search_error_keyboard() -> InlineKeyboardMarkup:
    """Shown after a fatal search error (both sources unavailable).

    Gives the user a way to retry the same query or close the message.
    """
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            BUTTON_RETRY,
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:retry",
            style="primary",
        )],
        [InlineKeyboardButton(BUTTON_CLOSE, callback_data=_task_callback("close", ""))],
    ])


def _movie_switch_keyboard(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Отменить и открыть фильм", callback_data=f"new:switch:{token}", style="primary")],
        [InlineKeyboardButton("⬅️ Вернуться", callback_data=f"new:resume:{token}")],
    ])


def _download_error_keyboard(
    *,
    index: int,
    can_queue: bool = False,
    can_retry: bool = True,
    movie_view: str | None = None,
) -> InlineKeyboardMarkup:
    """Shown on a torrent download failure.

    Offers actionable buttons depending on what's available:

    - **🔄 Повторить** — retry the same download (uses ``index`` into ``srch_results``).
      Default on; pass ``can_retry=False`` to hide (e.g. if the result is unrecoverable).
    - **⏳ Поставить в очередь** — only when ``can_queue=True``. The handler that
      processes this button is part of the pending-download-queue feature
      (gated by ``PENDING_DOWNLOADS_ENABLED``).
    - **✖️ Закрыть** — always present so the screen never dead-ends.
    """
    rows: list[list[InlineKeyboardButton]] = []
    if can_retry:
        rows.append([InlineKeyboardButton(
            "🔄 Повторить сейчас",
            callback_data=f"new:retry:{movie_view}:{index}" if movie_view else f"{SEARCH_CALLBACK_PREFIX}:retry_dl:{index}",
            style="primary",
        )])
    if can_queue:
        rows.append([InlineKeyboardButton(
            "⏳ Поставить в очередь",
            callback_data=f"new:queue:{movie_view}:{index}" if movie_view else f"{SEARCH_CALLBACK_PREFIX}:queue_dl:{index}",
            style="success",
        )])
    rows.append([InlineKeyboardButton(BUTTON_CLOSE, callback_data=_task_callback("close", ""))])
    return InlineKeyboardMarkup(rows)


def tracker_selection_label(indexers: list[dict], selected_ids: set[str]) -> str:
    """Human-readable label for the currently selected Jackett tracker set."""
    if not indexers:
        return "Rutracker"
    all_ids = {i["id"] for i in indexers}
    names = [i.get("name", i["id"]) for i in indexers if i["id"] in selected_ids]
    if not names:
        return "нет трекеров"
    if selected_ids >= all_ids:
        return "Все трекеры"
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]}, {names[1]}"
    return f"{names[0]} +{len(names) - 1}"


def _search_options_keyboard(tracker_label: str = "", intent: str | None = None) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(
            f"🎚 Что скачать: {_search_mode_label(intent)}",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:mode:options",
        )],
        [InlineKeyboardButton("🔍 Искать", callback_data=f"{SEARCH_CALLBACK_PREFIX}:quick", style="success")],
        [InlineKeyboardButton("⚙️ Доп. параметры", callback_data=f"{SEARCH_CALLBACK_PREFIX}:adv")],
    ]
    if tracker_label:
        rows.append([InlineKeyboardButton(
            f"🌐 Трекер: {tracker_label}",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:pick_tracker:options",
        )])
    rows.append([InlineKeyboardButton("❌ Отмена", callback_data=f"{SEARCH_CALLBACK_PREFIX}:cancel")])
    return InlineKeyboardMarkup(rows)


def _search_advanced_keyboard(
    settings: dict,
    tracker_label: str = "",
    intent: str | None = None,
) -> InlineKeyboardMarkup:
    quality = settings.get("quality", _SRCH_DEFAULT_SETTINGS["quality"])
    audio = settings.get("audio", False)
    subs = settings.get("subs", False)

    def q_btn(label: str, value: str) -> InlineKeyboardButton:
        prefix = "✅ " if quality == value else ""
        return InlineKeyboardButton(
            f"{prefix}{label}", callback_data=f"{SEARCH_CALLBACK_PREFIX}:quality:{value}"
        )

    def toggle_btn(label: str, key: str, active: bool) -> InlineKeyboardButton:
        prefix = "✅ " if active else ""
        return InlineKeyboardButton(
            f"{prefix}{label}", callback_data=f"{SEARCH_CALLBACK_PREFIX}:toggle:{key}"
        )

    rows = [
        [InlineKeyboardButton(
            f"🎚 Что скачать: {_search_mode_label(intent)}",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:mode:advanced",
        )],
        [q_btn(label, val) for label, val in _SRCH_QUALITY_OPTIONS],
        [toggle_btn("🎵 Оригинальная дорожка", "audio", audio)],
        [toggle_btn("💬 Субтитры", "subs", subs)],
    ]
    if tracker_label:
        rows.append([InlineKeyboardButton(
            f"🌐 Трекер: {tracker_label}",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:pick_tracker:advanced",
        )])
    rows.append([InlineKeyboardButton("🔍 Искать", callback_data=f"{SEARCH_CALLBACK_PREFIX}:do_search", style="success")])
    rows.append([InlineKeyboardButton("❌ Отмена", callback_data=f"{SEARCH_CALLBACK_PREFIX}:cancel")])
    return InlineKeyboardMarkup(rows)


SEARCH_PAGE_SIZE = 5


def _search_result_has_download_picker(result: dict) -> bool:
    if result.get("partial") or result.get("series"):
        return True
    return bool(_extract_series_base_query(str(result.get("title") or "")))


def _search_result_quality_keyboard(page: int = 0) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(label, callback_data=f"{SEARCH_CALLBACK_PREFIX}:result_quality:{value}")]
            for label, value in _SRCH_QUALITY_OPTIONS]
    rows.append([InlineKeyboardButton("⬅️ Назад", callback_data=f"{SEARCH_CALLBACK_PREFIX}:res_page:{page}")])
    return InlineKeyboardMarkup(rows)


def _search_results_keyboard(
    results: list[dict],
    page: int = 0,
    show_switch_trackers: bool = False,   # source=jackett  → "🔄 Сменить трекеры"
    show_retry_jackett: bool = False,     # source=rutracker → "↩️ Повторить через Jackett"
    show_direct_rutracker: bool = False,  # source=jackett  → "🔗 Rutracker напрямую"
    show_back_to_discovery: bool = False,
    show_back_to_cluster_picker: bool = False,
    series_master: bool = False,
    movie_view: str | None = None,
) -> InlineKeyboardMarkup:
    total = len(results)
    total_pages = max(1, (total + SEARCH_PAGE_SIZE - 1) // SEARCH_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    start = page * SEARCH_PAGE_SIZE
    visible = results[start : start + SEARCH_PAGE_SIZE]
    page_prefix = f"new:page:{movie_view}" if movie_view else f"{SEARCH_CALLBACK_PREFIX}:res_page"

    rows = []

    # Partial series need one extra choice before downloading: just this
    # torrent, this torrent + updates, or wait for the full season.
    if movie_view:
        # Bind a release number to this exact rendering, even if a later
        # film is opened in the same Telegram message.
        dl_row = [
            InlineKeyboardButton(
                f"⬇️ {start + i + 1}",
                callback_data=f"new:pick:{movie_view}:{start + i}",
                style="success",
            )
            for i, _ in enumerate(visible)
        ]
    elif series_master:
        dl_row = [
            InlineKeyboardButton(
                f"🎯 {start + i + 1}",
                callback_data=f"{SEARCH_CALLBACK_PREFIX}:bulk_plan:{start + i}",
                style="success",
            )
            for i, _result in enumerate(visible)
        ]
    else:
        dl_row = [
            InlineKeyboardButton(
                f"⬇️ {start + i + 1}",
                callback_data=(
                    f"{SEARCH_CALLBACK_PREFIX}:dl_pick:{start + i}"
                    if _search_result_has_download_picker(result)
                    else f"{SEARCH_CALLBACK_PREFIX}:dl:{start + i}"
                ),
                style="success",
            )
            for i, result in enumerate(visible)
        ]
    rows.append(dl_row)

    # Notification-only choices for partial results.
    sub_row = [] if series_master or movie_view else [
        InlineKeyboardButton(
            f"🔔 {start + i + 1}",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:sub_pick:{start + i}",
        )
        for i, result in enumerate(visible) if result.get("partial")
    ]
    if sub_row:
        rows.append(sub_row)

    if total_pages > 1:
        nav_row = []
        if page > 0:
            nav_row.append(
                InlineKeyboardButton("◀", callback_data=f"{page_prefix}:{page - 1}")
            )
        nav_row.append(
            InlineKeyboardButton(
                f"{page + 1}/{total_pages}",
                callback_data=f"{page_prefix}:{page}",
            )
        )
        if page < total_pages - 1:
            nav_row.append(
                InlineKeyboardButton("▶", callback_data=f"{page_prefix}:{page + 1}")
            )
        rows.append(nav_row)

    if not show_back_to_discovery:
        rows.append([InlineKeyboardButton(
            "🎞 Сменить качество", callback_data=f"{SEARCH_CALLBACK_PREFIX}:result_quality:open",
        )])
    if show_back_to_cluster_picker:
        rows.append([
            InlineKeyboardButton(
                "⬅️ К вариантам",
                callback_data=f"{SEARCH_CALLBACK_PREFIX}:cluster_back",
            )
        ])

    if show_switch_trackers:
        rows.append([
            InlineKeyboardButton(
                "🔄 Сменить трекеры",
                callback_data=f"{SEARCH_CALLBACK_PREFIX}:switch_trackers",
            )
        ])
    if show_retry_jackett:
        rows.append([
            InlineKeyboardButton(
                "↩️ Повторить через Jackett",
                callback_data=f"{SEARCH_CALLBACK_PREFIX}:switch_trackers",
            )
        ])
    if show_direct_rutracker:
        rows.append([
            InlineKeyboardButton(
                "🔗 Rutracker напрямую",
                callback_data=f"{SEARCH_CALLBACK_PREFIX}:direct_rt",
            )
        ])
    if show_back_to_discovery:
        rows.append([InlineKeyboardButton("🎬 ← Новинки", callback_data="new:back")])
    rows.append([InlineKeyboardButton("❌ Отмена", callback_data=f"{SEARCH_CALLBACK_PREFIX}:cancel")])
    return InlineKeyboardMarkup(rows)


_RUTRACKER_TOPIC_URL = "https://rutracker.org/forum/viewtopic.php?t={topic_id}"


def _search_after_add_keyboard(task_id: str) -> InlineKeyboardMarkup:
    """Keyboard shown in the success message when a series torrent was added.

    Includes a shortcut to search for another season of the same show,
    plus the standard task-management buttons.
    """
    return _download_added_keyboard(task_id, can_show_other_season=True)


def _season_back_to_picker_keyboard() -> InlineKeyboardMarkup:
    """Shown after a season-specific search returned 0 hits but the tracker
    has other seasons. Lets the user step back into the picker instead of
    having to restart the whole flow."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "⬅️ К выбору сезона",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:season_back_to_picker",
        )],
        [InlineKeyboardButton("❌ Отмена", callback_data=f"{SEARCH_CALLBACK_PREFIX}:cancel")],
    ])


def _season_input_keyboard() -> InlineKeyboardMarkup:
    """Shown while waiting for a manually typed season number."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "⬅️ К выбору сезона",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:season_back_to_picker",
        )],
        [InlineKeyboardButton("❌ Отмена", callback_data=f"{SEARCH_CALLBACK_PREFIX}:cancel")],
    ])


def _season_select_keyboard(
    total_seasons: int | None,
    plex_seasons: set[int] | None = None,
) -> InlineKeyboardMarkup:
    """Keyboard for choosing which season to search for.

    When *total_seasons* is known (2–20) numbered buttons are shown 5 per row,
    so the user can tap a season directly. Always includes 'Enter manually',
    'No filter' (search the whole series), 'Back' and 'Cancel'.

    When *plex_seasons* is provided, season buttons that already exist in the
    user's Plex library are prefixed with a '✅ ' marker — the callback_data
    is unchanged, so the user can still tap to re-download.
    """
    in_plex = plex_seasons or set()
    rows: list[list[InlineKeyboardButton]] = []

    if total_seasons and 1 < total_seasons <= 20:
        nums = list(range(1, total_seasons + 1))
        for i in range(0, len(nums), 5):
            rows.append([
                InlineKeyboardButton(
                    f"✅ {n}" if n in in_plex else str(n),
                    callback_data=f"{SEARCH_CALLBACK_PREFIX}:season:{n}",
                )
                for n in nums[i : i + 5]
            ])

    rows.append([
        InlineKeyboardButton(
            "✏️ Свой номер",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:season_input",
        ),
        InlineKeyboardButton(
            "🔎 Без сезона",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:season_skip",
        ),
    ])
    rows.append([
        InlineKeyboardButton(
            "⬅️ Назад",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:season_back",
        ),
        InlineKeyboardButton("❌ Отмена", callback_data=f"{SEARCH_CALLBACK_PREFIX}:cancel"),
    ])
    return InlineKeyboardMarkup(rows)


def _jackett_select_keyboard(
    indexers: list[dict],   # [{"id": "rutracker", "name": "RuTracker.org"}, ...]
    selected_ids: set[str],
    *,
    confirm_label: str = "🔍 Искать",
    show_back: bool = False,
) -> InlineKeyboardMarkup:
    """Keyboard for choosing which Jackett indexers to search.

    confirm_label: text for the confirm button ("🔍 Искать" when searching immediately,
                   "💾 Применить" when returning to the options/advanced screen).
    show_back:     show a «← Назад» button (used when opened from options/advanced).
    """
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []

    for idx in indexers:
        id_ = idx.get("id", "")
        if not id_:
            continue
        check = "☑️ " if id_ in selected_ids else "⬜ "
        abbr = _tracker_abbr(id_)
        row.append(
            InlineKeyboardButton(
                f"{check}{abbr}",
                callback_data=f"{SEARCH_CALLBACK_PREFIX}:{JACKETT_SELECT_PREFIX}_toggle:{id_}",
            )
        )
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)

    bottom: list[InlineKeyboardButton] = [
        InlineKeyboardButton(
            confirm_label,
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:{JACKETT_SELECT_PREFIX}_search",
            style="success",
        ),
    ]
    if show_back:
        bottom.append(InlineKeyboardButton(
            "⬅️ Назад",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:jk_back",
        ))
    else:
        bottom.append(InlineKeyboardButton(
            "❌ Отмена",
            callback_data=f"{SEARCH_CALLBACK_PREFIX}:cancel",
        ))
    rows.append(bottom)
    return InlineKeyboardMarkup(rows)


def users_keyboard(
    approved_users: dict,
    pending_users: dict[int, str] | None = None,
    *,
    back_to_admin: bool = True,
) -> InlineKeyboardMarkup:
    """Keyboard for the users management panel."""
    rows = [
        [InlineKeyboardButton(
            f"🚫 {info.get('name', '') or uid}",
            callback_data=f"{ACCESS_CALLBACK_PREFIX}:remove_confirm:{uid}",
        )]
        for uid, info in approved_users.items()
    ]
    for uid, label in (pending_users or {}).items():
        rows.append([
            InlineKeyboardButton(
                f"✅ {label or uid}",
                callback_data=f"{ACCESS_CALLBACK_PREFIX}:approve:{uid}",
                style="success",
            ),
            InlineKeyboardButton(
                "🚫 Отклонить",
                callback_data=f"{ACCESS_CALLBACK_PREFIX}:deny:{uid}",
                style="danger",
            ),
        ])
    rows.append([InlineKeyboardButton(
        BUTTON_REFRESH,
        callback_data=f"{ACCESS_CALLBACK_PREFIX}:users_refresh",
        style="primary",
    )])
    if back_to_admin:
        rows.append([InlineKeyboardButton("⬅️ Админ-панель", callback_data=f"{ADMIN_CALLBACK_PREFIX}:home")])
    else:
        rows.append([InlineKeyboardButton(BUTTON_CLOSE, callback_data=_task_callback("close", ""))])
    return InlineKeyboardMarkup(rows)


def movie_trackers_keyboard(
    all_trackers: list[dict],
    enabled_ids: set[str] | None,
) -> InlineKeyboardMarkup:
    """Keyboard for selecting which Jackett trackers participate in /new rating."""
    def _sort_key(idx: dict) -> tuple:
        is_off = enabled_ids is not None and idx.get("id", "") not in enabled_ids
        return (1 if is_off else 0, idx.get("name", idx.get("id", "")))

    rows = []
    for idx in sorted(all_trackers, key=_sort_key):
        id_ = idx.get("id", "")
        name = idx.get("name", id_)
        is_on = enabled_ids is None or id_ in enabled_ids
        check = "☑️ " if is_on else "⬜ "
        rows.append([InlineKeyboardButton(
            f"{check}{name}",
            callback_data=_admin_callback(f"tracker_toggle:{id_}"),
        )])
    some_disabled = enabled_ids is not None and any(
        idx.get("id", "") not in enabled_ids for idx in all_trackers
    )
    if some_disabled:
        rows.append([InlineKeyboardButton("➕ Включить все", callback_data=_admin_callback("tracker_enable_all"))])
    rows.append([InlineKeyboardButton(BUTTON_BACK, callback_data=_admin_callback("home"))])
    return InlineKeyboardMarkup(rows)
