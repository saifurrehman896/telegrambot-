import base64
import logging
import threading
import time
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from typing import Any, Dict, Optional, Sequence, Tuple, Union

import requests

logger = logging.getLogger(__name__)

try:
    from solders.hash import Hash
    from solders.keypair import Keypair
    from solders.pubkey import Pubkey
    from solders.transaction import Transaction
    from spl.token.constants import ASSOCIATED_TOKEN_PROGRAM_ID, TOKEN_PROGRAM_ID
    from spl.token.instructions import (
        TransferCheckedParams,
        create_idempotent_associated_token_account,
        get_associated_token_address,
        transfer_checked,
    )

    _SPL_LIBS_AVAILABLE = True
except ImportError:
    Keypair = Pubkey = Transaction = Hash = None  # type: ignore

    def create_idempotent_associated_token_account(*_args, **_kwargs):  # type: ignore
        raise RuntimeError("SPL Token helper not installed")

    def get_associated_token_address(*_args, **_kwargs):  # type: ignore
        raise RuntimeError("SPL Token helper not installed")

    def transfer_checked(*_args, **_kwargs):  # type: ignore
        raise RuntimeError("SPL Token helper not installed")

    TOKEN_PROGRAM_ID = ASSOCIATED_TOKEN_PROGRAM_ID = None  # type: ignore
    _SPL_LIBS_AVAILABLE = False


def _as_secret_bytes(secret: Optional[Union[Sequence[int], bytes, bytearray]]) -> Optional[bytes]:
    """Normalize assorted key formats into raw bytes."""
    if secret is None:
        return None
    if isinstance(secret, bytes):
        return secret
    if isinstance(secret, bytearray):
        return bytes(secret)
    try:
        return bytes(secret)  # type: ignore[arg-type]
    except Exception:
        return None


class BrokePayoutService:
    """Service object responsible for distributing Broke SPL tokens."""

    def __init__(
        self,
        rpc_url: Optional[str],
        admin_secret_key: Optional[Union[Sequence[int], bytes, bytearray]],
        token_mint: Optional[str],
        token_decimals: int,
    ) -> None:
        self._enabled = False
        self._keypair: Optional[Keypair] = None
        self._mint_pubkey: Optional[Pubkey] = None
        self._admin_pubkey: Optional[Pubkey] = None
        self._source_ata: Optional[Pubkey] = None
        self._token_decimals = token_decimals
        self._rpc_url = rpc_url
        self._session = requests.Session()
        self._lock = threading.Lock()

        if not _SPL_LIBS_AVAILABLE:
            logger.warning(
                "Solana SPL helper libraries not available; SPL payouts are disabled. "
                "Install the 'solana' package to enable payouts."
            )
            return

        secret_bytes = _as_secret_bytes(admin_secret_key)
        if not (rpc_url and secret_bytes and token_mint):
            logger.warning(
                "SPL payout service disabled. Missing configuration: "
                "rpc_url=%s, secret=%s, token_mint=%s",
                bool(rpc_url),
                bool(secret_bytes),
                bool(token_mint),
            )
            return

        try:
            self._keypair = Keypair.from_bytes(secret_bytes)
            self._mint_pubkey = Pubkey.from_string(token_mint)
            self._admin_pubkey = self._keypair.pubkey()
            self._source_ata = get_associated_token_address(
                owner=self._admin_pubkey,
                mint=self._mint_pubkey,
            )
            # Quick sanity check to ensure RPC is reachable
            self._get_latest_blockhash()
            self._enabled = True
            logger.info(
                "SPL payout service initialized. Admin wallet: %s, source ATA: %s",
                self._admin_pubkey,
                self._source_ata,
            )
        except Exception as exc:
            logger.error("Failed to initialize SPL payout service: %s", exc, exc_info=True)
            self._enabled = False

    def enabled(self) -> bool:
        """Return True when payouts are available."""
        return self._enabled

    def _rpc_request(self, method: str, params: Sequence[Any]) -> Dict[str, Any]:
        if not self._rpc_url:
            raise RuntimeError("RPC URL not configured.")

        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params,
        }

        response = self._session.post(self._rpc_url, json=payload, timeout=30)
        response.raise_for_status()
        data = response.json()
        if "error" in data:
            raise RuntimeError(data["error"])
        return data["result"]

    def _get_latest_blockhash(self) -> Hash:
        result = self._rpc_request("getLatestBlockhash", [{"commitment": "confirmed"}])
        blockhash = result["value"]["blockhash"]
        return Hash.from_string(blockhash)

    def _account_exists(self, pubkey: Pubkey) -> bool:
        try:
            result = self._rpc_request(
                "getAccountInfo",
                [
                    str(pubkey),
                    {"encoding": "base64", "commitment": "confirmed"},
                ],
            )
        except Exception as exc:
            logger.warning("Account existence check failed for %s: %s", pubkey, exc)
            return False
        return result.get("value") is not None

    def _send_transaction(self, transaction: Transaction) -> Optional[str]:
        tx_bytes = bytes(transaction)
        tx_b64 = base64.b64encode(tx_bytes).decode("utf-8")
        result = self._rpc_request(
            "sendTransaction",
            [
                tx_b64,
                {
                    "encoding": "base64",
                    "preflightCommitment": "confirmed",
                    "maxRetries": 3,
                },
            ],
        )

        signature = result if isinstance(result, str) else None

        if signature:
            if not self._confirm_signature(signature):
                logger.warning("Signature %s not yet confirmed after timeout.", signature)
        return signature

    def _confirm_signature(self, signature: str, timeout: float = 20.0) -> bool:
        """Poll the RPC node until the signature is confirmed or timeout occurs."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                result = self._rpc_request(
                    "getSignatureStatuses",
                    [
                        [signature],
                        {"searchTransactionHistory": True},
                    ],
                )
            except Exception as exc:
                logger.warning("Signature status check failed for %s: %s", signature, exc)
                time.sleep(1.0)
                continue

            value = result.get("value", [])
            status = value[0] if value else None
            if status and status.get("confirmationStatus") in ("confirmed", "finalized"):
                return True
            time.sleep(1.0)
        return False

    def payout(self, destination: str, amount: float) -> Tuple[bool, Optional[str], Optional[str]]:
        """
        Attempt to send `amount` Broke tokens to `destination`.

        Returns:
            (success, error_message, transaction_signature)
        """
        if (
            not self._enabled
            or not self._keypair
            or not self._mint_pubkey
            or not self._admin_pubkey
            or not self._source_ata
        ):
            return False, "Invalid payout source configuration.", None

        try:
            destination_pubkey = Pubkey.from_string(destination)
        except Exception as exc:
            return False, f"Invalid Solana wallet address: {exc}", None

        try:
            raw_amount = self._to_raw_amount(amount)
        except ValueError as exc:
            return False, str(exc), None

        try:
            destination_ata = get_associated_token_address(
                owner=destination_pubkey,
                mint=self._mint_pubkey,
            )
        except Exception as exc:
            logger.error("Failed to derive destination ATA: %s", exc, exc_info=True)
            return False, f"Failed to derive destination token account: {exc}", None

        try:
            with self._lock:
                instructions = []

                if not self._account_exists(self._source_ata):
                    instructions.append(
                        create_idempotent_associated_token_account(
                            payer=self._admin_pubkey,
                            owner=self._admin_pubkey,
                            mint=self._mint_pubkey,
                        )
                    )

                if not self._account_exists(destination_ata):
                    instructions.append(
                        create_idempotent_associated_token_account(
                            payer=self._admin_pubkey,
                            owner=destination_pubkey,
                            mint=self._mint_pubkey,
                        )
                    )

                instructions.append(
                    transfer_checked(
                        TransferCheckedParams(
                            program_id=TOKEN_PROGRAM_ID,
                            source=self._source_ata,
                            mint=self._mint_pubkey,
                            dest=destination_ata,
                            owner=self._admin_pubkey,
                            amount=raw_amount,
                            decimals=self._token_decimals,
                            signers=[],
                        )
                    )
                )

                blockhash = self._get_latest_blockhash()
                transaction = Transaction.new_signed_with_payer(
                    instructions,
                    self._admin_pubkey,
                    [self._keypair],
                    blockhash,
                )

                signature = self._send_transaction(transaction)
        except Exception as exc:
            logger.error("Failed to submit SPL payout transaction: %s", exc, exc_info=True)
            return False, f"Payout transaction failed: {exc}", None

        if not signature:
            return False, "Payout submission error: empty signature.", None

        logger.info(
            "SPL payout sent. Destination wallet: %s, amount: %s (raw=%s), signature: %s",
            destination_pubkey,
            amount,
            raw_amount,
            signature,
        )
        return True, None, signature

    def _to_raw_amount(self, amount: float) -> int:
        """Convert token amount (float) into base units (int)."""
        try:
            decimal_amount = Decimal(str(amount))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"Invalid payout amount '{amount}': {exc}") from exc

        if decimal_amount <= 0:
            raise ValueError("Payout amount must be greater than zero.")

        multiplier = Decimal(10) ** self._token_decimals
        raw_value = (decimal_amount * multiplier).to_integral_value(rounding=ROUND_DOWN)
        if raw_value <= 0:
            raise ValueError(
                f"Payout amount {amount} is too small for token decimals {self._token_decimals}."
            )
        return int(raw_value)
