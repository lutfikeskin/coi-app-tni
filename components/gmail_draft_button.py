from __future__ import annotations

from typing import Any

import streamlit as st

_GMAIL_DRAFT_BUTTON = st.components.v2.component(
    "gmail_draft_button",
    html='<button type="button" class="gmail-draft-button">Email COI</button>',
    css="""
    .gmail-draft-button {
        min-height: 2.5rem;
        padding: 0.5rem 0.75rem;
        border: 1px solid rgba(49, 51, 63, 0.2);
        border-radius: 0.5rem;
        background: var(--st-secondary-background-color);
        color: var(--st-text-color);
        font: inherit;
        font-weight: 400;
        cursor: pointer;
        white-space: nowrap;
    }

    .gmail-draft-button:hover {
        border-color: var(--st-primary-color);
        color: var(--st-primary-color);
    }

    .gmail-draft-button:focus-visible {
        outline: 2px solid var(--st-primary-color);
        outline-offset: 2px;
    }

    .gmail-draft-button:disabled {
        cursor: wait;
        opacity: 0.65;
    }
    """,
    js="""
    export default function(component) {
        const { parentElement, setTriggerValue } = component;
        const button = parentElement.querySelector('.gmail-draft-button');
        const registryKey = '__coiGmailDraftWindows';
        window[registryKey] = window[registryKey] || {};

        button.onclick = () => {
            button.disabled = true;
            button.textContent = 'Creating draft...';

            const requestId = crypto.randomUUID
                ? crypto.randomUUID()
                : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
            const popupName = `coi-gmail-${requestId}`;
            const popup = window.open('', popupName);
            const popupOpened = Boolean(popup);

            if (popupOpened) {
                window[registryKey][requestId] = popup;
                popup.document.title = 'Creating Gmail draft';
                popup.document.body.innerHTML =
                    '<main style="font:16px Arial,sans-serif;padding:32px">' +
                    '<h2>Creating Gmail draft...</h2>' +
                    '<p>The attached COI will open here shortly.</p></main>';
            }

            setTriggerValue('clicked', {
                request_id: requestId,
                popup_opened: popupOpened,
            });
        };

        return () => {
            button.onclick = null;
        };
    }
    """,
)

_GMAIL_DRAFT_DELIVERY = st.components.v2.component(
    "gmail_draft_delivery",
    html="<div aria-hidden='true'></div>",
    js="""
    export default function(component) {
        const { data, setTriggerValue } = component;
        const registryKey = '__coiGmailDraftWindows';
        const deliveredKey = '__coiGmailDraftDeliveries';
        window[registryKey] = window[registryKey] || {};
        window[deliveredKey] = window[deliveredKey] || new Set();

        const delivery = data && data.delivery;
        if (!delivery || !delivery.request_id || window[deliveredKey].has(delivery.request_id)) {
            return () => {};
        }

        window[deliveredKey].add(delivery.request_id);
        const popup = window[registryKey][delivery.request_id];
        if (popup && !popup.closed) {
            if (delivery.url) {
                popup.opener = null;
                popup.location.replace(delivery.url);
            } else {
                popup.document.title = 'Gmail draft failed';
                popup.document.body.innerHTML =
                    '<main style="font:16px Arial,sans-serif;padding:32px">' +
                    '<h2>Gmail draft could not be created</h2>' +
                    '<p>Return to the COI app and try again.</p></main>';
            }
            delete window[registryKey][delivery.request_id];
            setTriggerValue('delivered', { request_id: delivery.request_id });
        } else if (delivery.url) {
            setTriggerValue('delivery_failed', delivery);
        }

        return () => {};
    }
    """,
)


def gmail_draft_button(
    *,
    key: str,
):
    """Render the one-click Gmail draft button and return component events."""
    return _GMAIL_DRAFT_BUTTON(
        key=key,
        width="content",
        height="content",
        on_clicked_change=lambda: None,
    )


def gmail_draft_delivery(*, key: str, delivery: dict[str, Any]):
    """Deliver a completed draft URL to the tab opened by the button."""
    return _GMAIL_DRAFT_DELIVERY(
        key=key,
        data={"delivery": delivery},
        width="content",
        height=0,
        on_delivered_change=lambda: None,
        on_delivery_failed_change=lambda: None,
    )
