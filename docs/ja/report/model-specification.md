# レポートサービス モデル仕様

## 概要

レポートサービスのデータモデル仕様書です。MongoDBのコレクション構造、スキーマ定義、およびデータフローについて説明します。

## データベース設計

### データベース名
- `{tenant_id}_report` (例: `tenant001_report`)

### コレクション一覧

| コレクション名 | 用途 | 主なデータ |
|---------------|------|------------|
| report_transactions | 取引ログ保存 | カートからの取引データ |
| report_cashinout | 入出金ログ保存 | ターミナルからの入出金データ |
| report_open_close | 開閉店ログ保存 | ターミナルからの開閉店データ |
| report_daily_info | 日次情報保存 | 日次集計用のメタデータ |
| report_aggregate_data | 集計データ保存 | 生成されたレポートデータ |

## 詳細スキーマ定義

### 1. report_transactions コレクション

取引ログを保存するコレクション。kugel_commonの`BaseTransaction`構造を使用。

**注:** レポートサービスは専用のTransactionドキュメントモデルを持たず、共通ライブラリの`BaseTransaction`を直接使用します。構造の詳細はkugel_commonのドキュメントを参照してください。

**主要フィールド:**
- トランザクション識別子（tenant_id, store_code, terminal_no, transaction_no）
- ビジネス日付とカウンター情報
- 明細項目（line_items）、決済（payments）、税金（taxes）
- 金額と数量の合計
- レシート/ジャーナルテキスト

### 2. report_cashinout コレクション

入出金ログを保存するコレクション。

**継承:** `AbstractDocument`

```json
{
  "_id": "ObjectId",
  "tenant_id": "string",
  "store_code": "string",
  "store_name": "string",
  "terminal_no": "integer",
  "staff_id": "string",
  "staff_name": "string",
  "business_date": "string (YYYYMMDD)",
  "open_counter": "integer",
  "business_counter": "integer",
  "generate_date_time": "string (ISO 8601)",
  "amount": "float (正: 入金, 負: 出金)",
  "description": "string (入出金の理由・説明)",
  "receipt_text": "string",
  "journal_text": "string",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**フィールド説明:**
- `amount`: 入金の場合は正の値、出金の場合は負の値
- `description`: 入出金の理由や説明

### 3. report_open_close コレクション

開閉店ログを保存するコレクション。

**継承:** `AbstractDocument`

```json
{
  "_id": "ObjectId",
  "tenant_id": "string",
  "store_code": "string",
  "store_name": "string",
  "terminal_no": "integer",
  "staff_id": "string",
  "staff_name": "string",
  "business_date": "string (YYYYMMDD)",
  "open_counter": "integer",
  "business_counter": "integer",
  "operation": "string (open/close)",
  "generate_date_time": "string (ISO 8601)",
  "terminal_info": "TerminalInfoDocument (端末情報スナップショット)",
  "cart_transaction_count": "integer (close時の取引数)",
  "cart_transaction_last_no": "integer (close時の最終取引番号)",
  "cash_in_out_count": "integer (close時の現金操作数)",
  "cash_in_out_last_datetime": "string (close時の最終現金操作日時)",
  "receipt_text": "string",
  "journal_text": "string",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

### 4. report_daily_info コレクション

日次情報と検証ステータスを保存するコレクション。端末・営業日・開店回数ごとにデータ検証状態を管理。

**継承:** `AbstractDocument`

```json
{
  "_id": "ObjectId",
  "tenant_id": "string",
  "store_code": "string",
  "terminal_no": "integer",
  "business_date": "string (YYYYMMDD)",
  "open_counter": "integer",
  "verified": "boolean (検証完了フラグ)",
  "verified_update_time": "string (最終検証日時)",
  "verified_message": "string (検証結果メッセージ)",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**フィールド説明:**
- `verified`: データ検証が完了しているかどうか
- `verified_message`: 検証結果の詳細（成功/失敗理由）

### 5. レポート集計データ

レポートタイプごとに専用のドキュメントクラスを使用して集計データを保存します。

**実装構造:**
- `SalesReportDocument` - 売上レポート（コレクション: `report_sales`）
- `PaymentReportDocument` - 決済レポート（コレクション: `report_payment`）
- `CategoryReportDocument` - カテゴリレポート（コレクション: `report_category`）
- `ItemReportDocument` - 商品別レポート（コレクション: `report_item`）

**共通フィールド:**

| フィールド名 | 型 | 説明 |
|------------|------|-------------|
| tenant_id | string | テナント識別子 |
| store_code | string | 店舗コード |
| terminal_no | integer | 端末番号（nullは店舗合計） |
| business_date | string | 営業日（YYYYMMDD） |
| open_counter | integer | 開店カウンター（flashのみ） |
| report_scope | string | レポートスコープ（flash/daily） |

**SalesReportDocument追加フィールド:**
- `sales_gross`: 総売上（金額・数量・件数）
- `sales_net`: 純売上（金額・数量・件数）
- `discount_for_lineitems`: 明細割引
- `discount_for_subtotal`: 小計割引
- `returns`: 返品
- `voids`: 取消
- `taxes`: 税金集計リスト
- `payments`: 決済集計リスト。各行に `payment_code` とサブコード別の内訳 `variants`（`variant_code`・`variant_name`・`amount`・`count`）を持つ（issue #311）
- `cash`: 現金入出金サマリー
- `receipt_text`, `journal_text`: フォーマット済みテキスト。API の応答には、`receipt_text` から作る `receipts` も入る（[印刷する文書の一覧](../commons/common-function-spec.md#印刷する文書の一覧-receipt_documentpy)）

## インデックス定義

### report_transactions
- 複合インデックス: `tenant_id + store_code + terminal_no + business_date + tran_id` (ユニーク)
- 複合インデックス: `tenant_id + store_code + business_date + open_counter`
- 単一インデックス: `event_id` (ユニーク)
- 単一インデックス: `created_at`

### report_cashinout
- 複合インデックス: `tenant_id + store_code + terminal_no + business_date`
- 複合インデックス: `tenant_id + store_code + business_date + open_counter`
- 単一インデックス: `event_id` (ユニーク)
- 単一インデックス: `created_at`

### report_open_close
- 複合インデックス: `tenant_id + store_code + terminal_no + business_date + operation_type`
- 複合インデックス: `tenant_id + store_code + business_date + open_counter`
- 単一インデックス: `event_id` (ユニーク)
- 単一インデックス: `created_at`

### report_daily_info
- 複合インデックス: `tenant_id + store_code + business_date` (ユニーク)
- 単一インデックス: `all_terminals_closed`

### report_aggregate_data
- 複合インデックス: `tenant_id + store_code + terminal_no + business_date + report_scope + report_type`
- 複合インデックス: `tenant_id + store_code + business_date + open_counter + report_scope + report_type`

## データフロー

### イベント駆動データフロー

1. **取引ログ処理**
   - トピック: `tranlog_report`
   - ソース: カートサービス
   - 処理フロー:
     1. BaseTransactionを受信
     2. event_idで重複チェック（Dapr state store使用）
     3. TransactionLogModelに変換
     4. report_transactionsに保存
     5. 集計データを更新

2. **入出金ログ処理**
   - トピック: `cashlog_report`
   - ソース: ターミナルサービス
   - 処理フロー:
     1. BaseCashInOutを受信
     2. event_idで重複チェック
     3. CashInOutLogModelに変換
     4. report_cashinoutに保存
     5. 現金移動集計を更新

3. **開閉店ログ処理**
   - トピック: `opencloselog_report`
   - ソース: ターミナルサービス
   - 処理フロー:
     1. BaseOpenCloseを受信
     2. event_idで重複チェック
     3. OpenCloseLogModelに変換
     4. report_open_closeに保存
     5. report_daily_infoを更新

### レポート生成フロー

1. **フラッシュレポート**
   - リアルタイムでイベントデータを集計
   - 端末単位またはstore全体で生成
   - report_aggregate_dataに保存（report_scope="flash"）

2. **日次レポート**
   - 全端末の閉店確認後に生成
   - report_daily_infoで状態管理
   - データ検証（ログ数の一致確認）
   - report_aggregate_dataに保存（report_scope="daily"）

## プラグインアーキテクチャ

### レポートプラグインインターフェース
```python
class IReportPlugin(ABC):
    async def generate_report(
        self,
        store_code: str,
        terminal_no: int,
        business_counter: int,
        business_date: str,
        open_counter: int,
        report_scope: str,
        report_type: str,
        limit: int,
        page: int,
        sort: list[tuple[str, int]],
        business_date_from: str = None,
        business_date_to: str = None,
        **kwargs,
    ) -> dict[str, any]

    # 任意の機能
    def merge(self, reports: list[dict]) -> Any
    def from_saved(self, report: dict) -> Any
```

プラグインが実装しなければならないのは `generate_report` だけです。`generate_report` は、引数以外のキーワード引数も受け付ける必要があり、対応しないものは無視してかまいません。`merge`（複数端末の保存済み日報から1つのレポートを作る）と `from_saved`（保存済み日報をレポートに戻す）は任意で、プラグインが実装しない限り `NotImplementedError` を投げます。

### 実装済みプラグイン
`app/services/plugins/plugins.json` で設定します。
- **SalesReportMaker**: 売上レポート
- **CategoryReportMaker**: カテゴリー別レポート
- **ItemReportMaker**: 商品別レポート
- **PaymentReportMaker**: 支払いレポート
- **PromotionReportMaker**: 販促レポート

## 特記事項

1. **冪等性**: event_idによる重複防止とDapr state storeによる処理済み管理
2. **マルチテナント**: データベース名にテナントIDを含む完全分離
3. **パフォーマンス**: 適切なインデックスと集計データのキャッシュ
4. **拡張性**: プラグインアーキテクチャによる新レポートタイプの追加
5. **サーキットブレーカー**: DaprClientHelper経由で外部通信の障害対応
6. **データ整合性**: 日次レポート生成前の厳密なデータ検証

## サブコード別の集計（issue #311）

取引ログの支払行は `variant_code`（支払方法のサブコード）と `builtin_description`
（販売時点の支払方法の名前。`description` はサブコードの名前になる）を持てる。

- **売上レポート:** 支払を支払方法ごとに集計し、各行にサブコード別の内訳 `variants`
  （コードの昇順、サブコードなしは末尾）を付ける。行の名前は `builtin_description`
  （それが無い本機能以前の行は支払行の名前）、名前はいずれも期間内で最も新しい販売時点のもの。
  `count` は支払行の数なので、内訳の合計は行と一致する。
- **支払レポート:** `payment_summary` の各行にも `variants` を付ける。件数は行と同じく取引の数で、
  1 つの取引で同じ支払方法の 2 つのサブコードを使うとそれぞれに数えるため、内訳の件数の合計は行を上回ることがある。
  名前は現在の支払マスタ（全ページを読む）、無ければ最も新しい支払行の名前。
- 取引種別の符号（返品・取消はマイナス）は内訳にも掛かる。
- 印字（レシートデータ）は変えない。

## 商品別・分類別・販促レポートの件数（issue #388）

商品別・分類別（カテゴリー別）・販促レポートは、売上レポートと同じ考え方で取引を数える。3 つのレポートに共通の規則は次のとおり。

1. **売上件数** = 売上（101）− 売上の取消（201）
2. **返品件数** = 返品（102）− 返品の取消（202）
3. **純件数** = 売上件数 − 返品件数
4. 数える単位は明細ではなく取引。1 つの取引は、その行に入る明細がいくつあっても、その行で 1 件と数える。
5. 取引は保存された文書（`_id`）で見分ける（支払レポートと同じ）。`transaction_no` は開設のたびに振り直され、端末をまたいで重なる。
6. 合計（レポート合計と、商品別レポートの分類合計）は 1 つの取引を 1 件と数える。行の合計ではなく、それより小さくなることがある。たとえば 2 つの分類の商品を含む売上は、レポート合計では 1 件。
7. 純件数は負になりうる（例: 前日に売った商品を当日に返品した日）。0 に切り上げない。

明細の取消と取引の取消は、点数・金額と同じく数えない。

| 単位 | 純件数 | 売上件数 | 返品件数 |
|---|---|---|---|
| 行（商品・分類・販促） | `transaction_count` | `sales_transaction_count` | `return_transaction_count` |
| 分類合計（商品別レポート） | `category_total_transaction_count` | `category_total_sales_transaction_count` | `category_total_return_transaction_count` |
| レポート合計 | `total_transaction_count` | `total_sales_transaction_count` | `total_return_transaction_count` |

API は camelCase で返す（`transactionCount`、`salesTransactionCount`、`returnTransactionCount`、`categoryTotalSalesTransactionCount`、`totalSalesTransactionCount` など）。

- 合計は、同じ応答のほかの合計と同じ行を対象にする。分類別・販促レポートの 1 ページは、そのページの行の取引を数える。
- 日報は、精算済みのセッションの保存済みレポートを足し合わせたもの。1 つの取引は 1 つのセッションに属するので、セッションの件数を足してよい。
- この件数より前に保存された日報は、保存時の数字のまま。その日報の売上件数と返品件数は null（0 ではない）で、その日報を含む合算や期間のレポートでも、行・合計とも null になる。
- そうした合算や期間のレポートでも `transaction_count` は足し合わせるので、保存済みの日報の古い数え方（明細の数で、取消と返品も足す）と、ほかの日報の新しい純件数が混ざる。
- 点数と金額は変わらない。件数を印字しない商品別・分類別レポートの印字も変わらない。

例: 1 端末・1 日。おにぎりとパンは分類「食品」、お茶は「飲料」。おにぎりに販促がある。売上 1: おにぎり x2、お茶 x1、おにぎり x1（別の明細）、売上 2: パン x1、お茶 x1、売上 3: おにぎり x1、4: 3 の返品、売上 5: お茶 x1、6: 5 の取消。

| レポート | 行 | 売上 | 返品 | 純 |
|---|---|---|---|---|
| 商品別 | おにぎり | 2 | 1 | 1 |
| 商品別 | お茶 | 2 | 0 | 2 |
| 商品別 | パン | 1 | 0 | 1 |
| 商品別 | レポート合計 | 3 | 1 | 2 |
| 分類別 | 食品 | 3 | 1 | 2 |
| 分類別 | 飲料 | 2 | 0 | 2 |
| 分類別 | レポート合計 | 3 | 1 | 2 |
| 販促 | おにぎりの販促 | 2 | 1 | 1 |
