# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
"""
カートサービス固有のエラーコードとエラーメッセージの定義
"""

from kugel_common.exceptions.error_codes import ErrorMessage as CommonErrorMessage


class CartErrorCode:
    """
    カートサービス固有のエラーコード定義

    コード体系: XXYYZZ
    XX: エラーカテゴリ
    YY: サブカテゴリ
    ZZ: 詳細コード

    カートサービス用に予約された範囲:
    - 401xx: カート操作関連
    - 402xx: 商品登録関連
    - 403xx: 支払関連
    - 404xx: その他
    """

    # カート操作関連エラー (401xx)
    CART_CREATE_ERROR = "401001"  # カートの作成に失敗
    CART_NOT_FOUND = "401002"  # カートが見つからない
    CART_SAVE_ERROR = "401003"  # カートの保存に失敗
    CART_STORE_UNAVAILABLE = "401004"  # the store holding this cart cannot be reached right now

    # 商品登録関連エラー (402xx)
    ITEM_NOT_FOUND = "402001"  # 対象商品が見つからない
    AMOUNT_LESS_THAN_DISCOUNT = "402002"  # 商品金額が値引金額より小さい
    BALANCE_LESS_THAN_DISCOUNT = "402003"  # 残高が値引金額より小さい
    DISCOUNT_ALLOCATION_ERROR = "402004"  # 値引の按分処理に失敗
    DISCOUNT_RESTRICTION = "402005"  # 値引禁止商品
    LINE_ITEM_NOT_FOUND = "402006"  # 指定の明細行が存在しない
    QUANTITY_BELOW_MINIMUM = "402007"  # 数量が 1 未満
    UNIT_PRICE_NEGATIVE = "402008"  # 単価がマイナス
    INVALID_DISCOUNT_VALUE = "402009"  # 値引の値が範囲外（マイナスの定額、0〜100 以外の率）

    # 支払関連エラー (403xx)
    BALANCE_ZERO = "403001"  # 残高が既にゼロ
    BALANCE_GREATER_THAN_ZERO = "403002"  # 残高が残っている
    BALANCE_MINUS = "403003"  # 残高がマイナス
    DEPOSIT_OVER = "403004"  # 預かり金額が残高より多い
    ALREADY_VOIDED = "403005"  # 既に取消済み
    ALREADY_REFUNDED = "403006"  # 既に返品済み
    EXTERNAL_PAYMENT_DETAIL_INVALID = "403008"  # the payment terminal's result does not prove the payment (issue #207)
    EXTERNAL_PAYMENT_TXN_CONFLICT = "403009"  # the paymentTxnId is in use for a different payment (issue #207)
    REFUND_NOT_ALLOWED = "403014"  # the payment method cannot be used to refund (can_refund=false)
    REFUND_LIMIT_EXCEEDED = "403015"  # the refund by a payment method exceeds its limit_amount
    PAYMENT_LIMIT_EXCEEDED = "403017"  # the amount a payment method covers in the cart exceeds its limit_amount
    PAYMENT_VARIANT_NOT_FOUND = "403018"  # the payment method has no variant with the given code (issue #311)
    PAYMENT_VARIANT_INACTIVE = "403019"  # the given payment variant is stopped (issue #311)
    PAYMENT_VARIANT_REQUIRED = "403020"  # several active variants and none given (issue #311)
    RETURN_TENDER_NOT_ALLOWED = "403021"  # a return refunds by neither a tender of the sale nor cash (issue #311)
    RETURN_AMOUNT_EXCEEDS_ORIGINAL = "403022"  # a refund to a sale tender over what it took (issue #311)

    # Snapshot / restore errors (4015xx, issue #148)
    SNAPSHOT_SIGNATURE_MISMATCH = "401501"  # Signature verification failed (tampered)
    SNAPSHOT_INVALID = "401502"  # Missing signature / malformed envelope
    SNAPSHOT_UNKNOWN_KID = "401503"  # Unknown or expired signing key id
    SNAPSHOT_VERSION_UNSUPPORTED = "401504"  # Unsupported snapshot schema version
    SNAPSHOT_SCOPE_VIOLATION = "401505"  # Tenant / store scope mismatch
    SNAPSHOT_TERMINAL_STATE = "401506"  # Snapshot of a finalized (terminal-state) cart
    SNAPSHOT_GENERATION_FAILED = "401507"  # Internal snapshot generation failure (degraded)

    # Client-carried cart phase 2 (4015xx, issue #156)
    SNAPSHOT_REQUIRED = "401508"  # Snapshot-less mutating request rejected (REQUIRED mode)
    REQUEST_BODY_TOO_LARGE = "401509"  # Request body exceeds the size guard (compressed or not)
    SEQUENCE_ANOMALY = "401510"  # Transaction sequence duplicate/gap detected (audit)
    FINALIZE_CONFLICT = "401511"  # cart_id already finalized as a different transaction
    SNAPSHOT_CART_ID_MISMATCH = "401512"  # Carried snapshot addresses a different cart than the URL
    TRANSACTION_AMBIGUOUS = "401513"  # transaction_no matches several open sessions; business_counter needed
    VOID_OUT_OF_SESSION = "401514"  # void is limited to the terminal's current business date and open session
    CART_PATH_MISMATCH = "401515"  # the cart was opened for the other path (issue #192)
    CART_SIZE_BUDGET_EXCEEDED = "401516"  # the cart would no longer fit in a request the client can send back
    CART_SCOPE_VIOLATION = "401517"  # the cached cart belongs to another tenant or store than the caller
    FINALIZE_NUMBERING_REQUIRED = "401518"  # a carried finalize omitted its numbering (seq / receiptCounter / time)

    # その他エラー (404xx)
    TERMINAL_STATUS_ERROR = "404001"  # 端末ステータスエラー
    SIGN_IN_OUT_ERROR = "404002"  # サインイン・サインアウトエラー
    EXTERNAL_SERVICE_ERROR = "404003"  # 外部サービスエラー
    INTERNAL_ERROR = "404004"  # 内部処理エラー
    DELIVERY_ACK_TENANT_MISMATCH = "404005"  # a delivery acknowledgement for another tenant than its token (issue #391)
    DELIVERY_ACK_SERVICE_MISMATCH = "404006"  # a delivery acknowledgement for another service than its token (issue #391)
    UNEXPECTED_ERROR = "404999"  # 想定外のエラー


class CartErrorMessage:
    """
    カートサービス固有のエラーメッセージ定義
    """

    # 各言語のエラーメッセージ
    MESSAGES = {
        # 日本語のエラーメッセージ
        "ja": {
            # カート操作関連
            CartErrorCode.CART_CREATE_ERROR: "カートの作成に失敗しました",
            CartErrorCode.CART_NOT_FOUND: "カートが見つかりません",
            CartErrorCode.CART_SAVE_ERROR: "カートの保存に失敗しました",
            CartErrorCode.CART_STORE_UNAVAILABLE: "カートの保存先に一時的に接続できません。しばらくしてから再試行するか、新しい取引で続けてください",
            # 商品登録関連
            CartErrorCode.ITEM_NOT_FOUND: "対象商品が見つかりません",
            CartErrorCode.BALANCE_ZERO: "残高はすでに０です",
            CartErrorCode.BALANCE_GREATER_THAN_ZERO: "残高が残っています",
            CartErrorCode.BALANCE_MINUS: "残高がマイナスです",
            CartErrorCode.DEPOSIT_OVER: "預かり金額が残高より多いです",
            CartErrorCode.ALREADY_VOIDED: "この取引は既に取消済みです",
            CartErrorCode.ALREADY_REFUNDED: "この取引は既に返品済みです",
            CartErrorCode.EXTERNAL_PAYMENT_DETAIL_INVALID: "決済端末の結果が正しくないため、支払いを記録できません",
            CartErrorCode.EXTERNAL_PAYMENT_TXN_CONFLICT: "この決済トランザクションIDは別の支払いで使用されています",
            CartErrorCode.REFUND_NOT_ALLOWED: "返金に使えない支払方法です",
            CartErrorCode.REFUND_LIMIT_EXCEEDED: "支払方法の返金上限額を超えています",
            CartErrorCode.PAYMENT_LIMIT_EXCEEDED: "この支払方法の上限額を超えています",
            CartErrorCode.PAYMENT_VARIANT_NOT_FOUND: "指定したサブコードはこの支払方法にありません",
            CartErrorCode.PAYMENT_VARIANT_INACTIVE: "指定したサブコードは停止中です",
            CartErrorCode.PAYMENT_VARIANT_REQUIRED: "この支払方法はサブコードの指定が必要です",
            CartErrorCode.RETURN_TENDER_NOT_ALLOWED: "返品は売上時の支払種別か現金でのみ返金できます",
            CartErrorCode.RETURN_AMOUNT_EXCEEDS_ORIGINAL: "売上時の支払金額を超えて返金することはできません",
            # ディスカウント関連
            CartErrorCode.AMOUNT_LESS_THAN_DISCOUNT: "値引金額が商品金額より多いです",
            CartErrorCode.BALANCE_LESS_THAN_DISCOUNT: "値引金額が残高より多いです",
            CartErrorCode.DISCOUNT_ALLOCATION_ERROR: "値引の按分処理に失敗しました",
            CartErrorCode.DISCOUNT_RESTRICTION: "値引禁止商品です",
            CartErrorCode.LINE_ITEM_NOT_FOUND: "指定の明細行が存在しません",
            CartErrorCode.QUANTITY_BELOW_MINIMUM: "数量は 1 以上を指定してください",
            CartErrorCode.UNIT_PRICE_NEGATIVE: "単価にマイナスは指定できません",
            CartErrorCode.INVALID_DISCOUNT_VALUE: "値引の値が範囲外です",
            # スナップショット/restore 関連
            CartErrorCode.SNAPSHOT_SIGNATURE_MISMATCH: "スナップショットの署名が一致しません",
            CartErrorCode.SNAPSHOT_INVALID: "スナップショットの形式が不正です",
            CartErrorCode.SNAPSHOT_UNKNOWN_KID: "スナップショットの署名鍵が不明または期限切れです",
            CartErrorCode.SNAPSHOT_VERSION_UNSUPPORTED: "スナップショットのバージョンが未対応です",
            CartErrorCode.SNAPSHOT_SCOPE_VIOLATION: "スナップショットのテナントまたは店舗が一致しません",
            CartErrorCode.SNAPSHOT_TERMINAL_STATE: "確定済み取引のスナップショットは復元できません",
            CartErrorCode.SNAPSHOT_GENERATION_FAILED: "スナップショットの生成に失敗しました",
            CartErrorCode.SNAPSHOT_REQUIRED: "このリクエストにはスナップショットの同梱が必要です",
            CartErrorCode.REQUEST_BODY_TOO_LARGE: "リクエストボディが大きすぎます",
            CartErrorCode.SEQUENCE_ANOMALY: "取引連番の重複または欠番を検出しました",
            CartErrorCode.FINALIZE_CONFLICT: "このカートは別の取引として既に確定済みです",
            CartErrorCode.CART_PATH_MISMATCH: "このカートは別の経路で開始されています",
            CartErrorCode.CART_SIZE_BUDGET_EXCEEDED: "この明細を追加すると取引が大きくなりすぎます。ここまでで会計を締めて、残りを別取引にしてください",
            CartErrorCode.CART_SCOPE_VIOLATION: "このカートは別のテナントまたは店舗のものです",
            CartErrorCode.FINALIZE_NUMBERING_REQUIRED: "スナップショットを同梱した確定には採番（seq / receiptCounter / transactionDatetime）が必要です",
            CartErrorCode.SNAPSHOT_CART_ID_MISMATCH: "スナップショットのカートIDがURLのカートIDと一致しません",
            CartErrorCode.TRANSACTION_AMBIGUOUS: "取引番号が複数の営業回数に該当します。business_counter を指定してください",
            CartErrorCode.VOID_OUT_OF_SESSION: "取消は当日かつ現在の営業回数の取引のみ可能です。過去の取引は返品で処理してください",
            # その他
            CartErrorCode.TERMINAL_STATUS_ERROR: "端末の状態を確認してください",
            CartErrorCode.SIGN_IN_OUT_ERROR: "担当者の登録状況を確認してください",
            CartErrorCode.EXTERNAL_SERVICE_ERROR: "外部サービスエラーが発生しました",
            CartErrorCode.INTERNAL_ERROR: "内部処理エラーが発生しました",
            CartErrorCode.DELIVERY_ACK_TENANT_MISMATCH: "配信状態の通知のテナントが認証トークンのテナントと一致しません",
            CartErrorCode.DELIVERY_ACK_SERVICE_MISMATCH: "配信状態の通知のサービスが認証トークンのサービスと一致しません",
            CartErrorCode.UNEXPECTED_ERROR: "想定外のエラーが発生しました",
        },
        # 英語のエラーメッセージ
        "en": {
            # カート操作関連
            CartErrorCode.CART_CREATE_ERROR: "Cart creation failed",
            CartErrorCode.CART_NOT_FOUND: "Cart not found",
            CartErrorCode.CART_SAVE_ERROR: "Failed to save cart",
            CartErrorCode.CART_STORE_UNAVAILABLE: "The store holding this cart is temporarily unreachable; retry shortly or continue in a new transaction",
            # 商品登録関連
            CartErrorCode.ITEM_NOT_FOUND: "Item not found",
            CartErrorCode.BALANCE_ZERO: "Balance is already zero",
            CartErrorCode.BALANCE_GREATER_THAN_ZERO: "Balance is greater than zero",
            CartErrorCode.BALANCE_MINUS: "Balance is minus",
            CartErrorCode.DEPOSIT_OVER: "Deposit amount is more than balance",
            CartErrorCode.ALREADY_VOIDED: "This transaction has already been voided",
            CartErrorCode.ALREADY_REFUNDED: "This transaction has already been refunded",
            CartErrorCode.EXTERNAL_PAYMENT_DETAIL_INVALID: "The payment terminal's result does not prove this payment",
            CartErrorCode.EXTERNAL_PAYMENT_TXN_CONFLICT: "The payment transaction id is in use for a different payment",
            CartErrorCode.REFUND_NOT_ALLOWED: "This payment method cannot be used to refund",
            CartErrorCode.REFUND_LIMIT_EXCEEDED: "The refund exceeds the limit configured for this payment method",
            CartErrorCode.PAYMENT_LIMIT_EXCEEDED: "The payment exceeds the limit configured for this payment method",
            CartErrorCode.PAYMENT_VARIANT_NOT_FOUND: "The payment method has no variant with this code",
            CartErrorCode.PAYMENT_VARIANT_INACTIVE: "The payment variant is stopped",
            CartErrorCode.PAYMENT_VARIANT_REQUIRED: "This payment method needs a variant to be given",
            CartErrorCode.RETURN_TENDER_NOT_ALLOWED: "A return can only be refunded by a tender of the sale or by cash",
            CartErrorCode.RETURN_AMOUNT_EXCEEDS_ORIGINAL: "The refund exceeds what the sale took by this tender",
            # ディスカウント関連
            CartErrorCode.AMOUNT_LESS_THAN_DISCOUNT: "Amount is less than discount",
            CartErrorCode.BALANCE_LESS_THAN_DISCOUNT: "Balance is less than discount",
            CartErrorCode.DISCOUNT_ALLOCATION_ERROR: "Discount allocation error",
            CartErrorCode.DISCOUNT_RESTRICTION: "Discount restriction",
            CartErrorCode.LINE_ITEM_NOT_FOUND: "Line item not found",
            CartErrorCode.QUANTITY_BELOW_MINIMUM: "Quantity must be 1 or more",
            CartErrorCode.UNIT_PRICE_NEGATIVE: "Unit price cannot be negative",
            CartErrorCode.INVALID_DISCOUNT_VALUE: "Discount value is out of range",
            # スナップショット/restore 関連
            CartErrorCode.SNAPSHOT_SIGNATURE_MISMATCH: "Snapshot signature mismatch",
            CartErrorCode.SNAPSHOT_INVALID: "Invalid snapshot envelope",
            CartErrorCode.SNAPSHOT_UNKNOWN_KID: "Unknown or expired snapshot signing key",
            CartErrorCode.SNAPSHOT_VERSION_UNSUPPORTED: "Unsupported snapshot schema version",
            CartErrorCode.SNAPSHOT_SCOPE_VIOLATION: "Snapshot tenant or store scope mismatch",
            CartErrorCode.SNAPSHOT_TERMINAL_STATE: "Cannot restore a snapshot of a finalized transaction",
            CartErrorCode.SNAPSHOT_GENERATION_FAILED: "Snapshot generation failed",
            CartErrorCode.SNAPSHOT_REQUIRED: "This request requires a carried snapshot",
            CartErrorCode.REQUEST_BODY_TOO_LARGE: "Request body too large",
            CartErrorCode.SEQUENCE_ANOMALY: "Transaction sequence duplicate or gap detected",
            CartErrorCode.FINALIZE_CONFLICT: "This cart was already finalized as a different transaction",
            CartErrorCode.CART_PATH_MISMATCH: "This cart was opened for the other request path",
            CartErrorCode.CART_SIZE_BUDGET_EXCEEDED: "Adding this line would make the transaction too large to carry; settle what is in the cart and start another transaction for the rest",
            CartErrorCode.CART_SCOPE_VIOLATION: "This cart belongs to another tenant or store",
            CartErrorCode.FINALIZE_NUMBERING_REQUIRED: "A finalize that carries a snapshot must carry its numbering (seq / receiptCounter / transactionDatetime)",
            CartErrorCode.SNAPSHOT_CART_ID_MISMATCH: "Carried snapshot addresses a different cart than the URL",
            CartErrorCode.TRANSACTION_AMBIGUOUS: "transaction_no matches more than one open session",
            CartErrorCode.VOID_OUT_OF_SESSION: "Void is limited to the current business date and open session",
            # その他
            CartErrorCode.TERMINAL_STATUS_ERROR: "Check terminal status",
            CartErrorCode.SIGN_IN_OUT_ERROR: "Check sign-in/out status",
            CartErrorCode.EXTERNAL_SERVICE_ERROR: "External service error occurred",
            CartErrorCode.INTERNAL_ERROR: "Internal processing error occurred",
            CartErrorCode.DELIVERY_ACK_TENANT_MISMATCH: "The tenant of the delivery acknowledgement does not match its token",
            CartErrorCode.DELIVERY_ACK_SERVICE_MISMATCH: "The service of the delivery acknowledgement does not match its token",
            CartErrorCode.UNEXPECTED_ERROR: "Unexpected error occurred",
        },
    }

    # 共通エラーメッセージクラスを拡張
    @classmethod
    def extend_messages(cls):
        """
        共通エラーメッセージに、カートサービス固有のエラーメッセージを追加する
        """
        # 共通エラーメッセージに拡張
        CommonErrorMessage.MESSAGES["ja"].update(cls.MESSAGES["ja"])
        CommonErrorMessage.MESSAGES["en"].update(cls.MESSAGES["en"])

    @classmethod
    def get_message(cls, error_code, default_message=None, lang=None):
        """
        エラーコードに対応するメッセージを取得する

        Args:
            error_code: エラーコード
            default_message: デフォルトメッセージ（コードに対応するメッセージがない場合）
            lang: 言語コード（"ja"または"en"、Noneの場合はデフォルト言語を使用）

        Returns:
            対応するエラーメッセージ
        """
        # デフォルト言語の設定
        if lang is None:
            lang = CommonErrorMessage.DEFAULT_LANGUAGE

        # サポートされていない言語の場合はデフォルト言語を使用
        if lang not in CommonErrorMessage.SUPPORTED_LANGUAGES:
            lang = CommonErrorMessage.DEFAULT_LANGUAGE

        # 指定された言語でエラーコードに対応するメッセージを取得
        message = cls.MESSAGES.get(lang, {}).get(error_code)

        # メッセージが見つからない場合
        if message is None:
            # 指定されたデフォルトメッセージがある場合はそれを使用
            if default_message:
                return default_message

            # デフォルト言語で再試行
            if lang != CommonErrorMessage.DEFAULT_LANGUAGE:
                message = cls.MESSAGES.get(CommonErrorMessage.DEFAULT_LANGUAGE, {}).get(error_code)

            # それでも見つからない場合はデフォルトエラーメッセージを使用
            if message is None:
                return CommonErrorMessage.DEFAULT_ERROR_MESSAGES.get(
                    lang, CommonErrorMessage.DEFAULT_ERROR_MESSAGES.get(CommonErrorMessage.DEFAULT_LANGUAGE)
                )

        return message


# アプリケーション起動時にカートサービス固有のエラーメッセージを共通エラーメッセージに追加
CartErrorMessage.extend_messages()
