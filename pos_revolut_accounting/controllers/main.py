import hashlib
import hmac
import json
import logging
import os

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)

WEBHOOK_EVENTS = ("PAYOUT_INITIATED", "PAYOUT_COMPLETED", "PAYOUT_FAILED")


def _global_signing_secret():
    """Global fallback signing secret.

    Primary: the Odoo process environment (ODOO_REVOLUT_WEBHOOK_SECRET,
    injected from a 0600 environment file). Fallback: the ``[options]`` key
    ``revolut_webhook_secret`` in odoo.conf (read via odoo.tools.config).
    """
    secret = os.environ.get("ODOO_REVOLUT_WEBHOOK_SECRET")
    if secret:
        return secret
    from odoo.tools import config
    return config.get("revolut_webhook_secret") or ""


def _signing_secret(payment_method=None):
    """Per-webhook signing secret if the payment method has one, else global."""
    if payment_method and payment_method.revolut_webhook_signing_secret:
        return payment_method.revolut_webhook_signing_secret
    return _global_signing_secret()


def _verify_signature(raw_body, signature_header, timestamp_header, secret):
    """Verify a Revolut v1 webhook signature.

    payload_to_sign = "v1.{timestamp}.{raw_payload}"
    signature = HMAC-SHA256(secret, payload_to_sign) hex, prefixed "v1=".
    """
    if not secret or not signature_header or not timestamp_header:
        return False
    if not signature_header.startswith("v1="):
        return False
    provided = signature_header[3:]
    payload_to_sign = f"v1.{timestamp_header}.{raw_body}".encode("utf-8")
    computed = hmac.new(
        secret.encode("utf-8"), payload_to_sign, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(computed, provided)


class RevolutAccountingWebhook(http.Controller):

    @http.route(
        "/pos_revolut_accounting/webhook",
        type="http",
        methods=["POST"],
        auth="public",
        csrf=False,
    )
    def revolut_payout_webhook(self, **kwargs):
        raw_body = request.httprequest.get_data(as_text=True)
        signature = request.httprequest.headers.get("Revolut-Signature", "")
        timestamp = request.httprequest.headers.get("Revolut-Request-Timestamp", "")
        try:
            payload = json.loads(raw_body)
        except ValueError:
            _logger.warning("Revolut webhook rejected: invalid JSON")
            return request.make_response("", status=400)
        event = payload.get("event") or payload.get("type") or ""
        if event not in WEBHOOK_EVENTS:
            _logger.info("Revolut webhook ignored event %s", event)
            return request.make_response("", status=200)
        data = payload.get("data") or {}
        payout_payload = data.get("payout") if isinstance(data, dict) else None
        if not isinstance(payout_payload, dict):
            payout_payload = data if isinstance(data, dict) else {}
        payout_payload = dict(payout_payload)
        method = self._resolve_payment_method(payout_payload)
        secret = _signing_secret(method)
        if not _verify_signature(raw_body, signature, timestamp, secret):
            _logger.warning("Revolut webhook rejected: invalid signature")
            return request.make_response("", status=401)
        if event == "PAYOUT_COMPLETED":
            payout_payload.setdefault("state", "completed")
        elif event == "PAYOUT_FAILED":
            payout_payload.setdefault("state", "failed")
        elif event == "PAYOUT_INITIATED":
            payout_payload.setdefault("state", "processing")
        try:
            if not method:
                _logger.warning("Revolut webhook: no payment method for payout %s",
                                payout_payload.get("id"))
                return request.make_response("", status=200)
            request.env["pos.revolut.payout"].sudo()._revolut_payout_from_api(
                payout_payload, method,
            )
        except Exception:  # noqa: BLE001 - always acknowledge to avoid retries storm
            _logger.exception("Revolut webhook processing failed for payout %s",
                             payout_payload.get("id"))
        return request.make_response("", status=200)

    def _resolve_payment_method(self, payout_payload):
        """Find the Revolut payment method for the payout's currency/company.

        Resolution order:
        1. An existing payout record with the same payout_id (idempotent
           redelivery keeps its original payment method).
        2. A Revolut method whose company currency matches the payout
           currency. If exactly one such method exists, use it.
        3. Otherwise return an empty recordset (the webhook is acknowledged
           but nothing is booked) — never guess between several companies.
        """
        Payout = request.env["pos.revolut.payout"].sudo()
        payout_id = payout_payload.get("id")
        if payout_id:
            existing = Payout.search([("payout_id", "=", payout_id)], limit=1)
            if existing:
                return existing.payment_method_id
        currency_code = (payout_payload.get("currency") or "").upper()
        currency = request.env["res.currency"].sudo().search([
            ("name", "=", currency_code),
        ], limit=1)
        if not currency:
            return request.env["pos.payment.method"].sudo().browse()
        methods = request.env["pos.payment.method"].sudo().search([
            ("use_payment_terminal", "=", "revolut"),
            ("company_id.currency_id", "=", currency.id),
        ])
        if len(methods) == 1:
            return methods
        _logger.warning(
            "Revolut webhook: %s Revolut payment methods match currency %s; "
            "cannot resolve a payment method for payout %s",
            len(methods), currency_code, payout_id,
        )
        return request.env["pos.payment.method"].sudo().browse()
