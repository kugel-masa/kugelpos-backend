# マスターデータサービス モデル仕様

## 概要

マスターデータサービスは、Kugelpos POSシステムの基幹となる参照データを管理します。スタッフ情報、商品マスター、支払方法、税金設定、システム設定、商品ブック（POS UI）などの静的データを一元管理し、他のサービスに提供します。マルチテナントアーキテクチャに対応し、階層的な設定管理を実装しています。

## データベースドキュメントモデル

すべてのドキュメントモデルは`BaseDocumentModel`を継承しています。

### 1. StaffMasterDocument（スタッフマスター）

スタッフ情報と認証データを管理するドキュメント。

**コレクション名:** `master_staff`

**継承:** `AbstractDocument`

**フィールド定義:**

| フィールド名 | 型 | 必須 | 説明 |
|------------|------|----------|-------------|
| tenant_id | string | - | テナント識別子 |
| id | string | - | スタッフID（一意識別子） |
| name | string | - | スタッフ名 |
| pin_hash | string | - | 認証PINのbcryptハッシュ。PINの無いスタッフでは空 |
| pin | string | - | `pin_hash` がある場合は無作為な詰め物で、PINではない。`pin_hash` 導入前のレコードでは入力どおりのPINで、最初に照合が成功したときにハッシュ化する（#357） |
| status | string | - | スタッフ状態（active/inactive） |
| roles | array[string] | - | 役割リスト（デフォルト: []） |

**インデックス:**
- ユニーク: (tenant_id, id)

### 2. ItemCommonMasterDocument（商品共通マスター）

全店舗で共通の商品基本情報を管理するドキュメント。

**コレクション名:** `master_item_common`

**継承:** `AbstractDocument`

**フィールド定義:**

| フィールド名 | 型 | 必須 | 説明 |
|------------|------|----------|-------------|
| tenant_id | string | - | テナント識別子 |
| item_code | string | - | 商品コード |
| description | string | - | 商品説明 |
| description_short | string | - | 短縮説明 |
| description_long | string | - | 詳細説明 |
| category_code | string | - | カテゴリーコード |
| unit_price | float | - | 標準販売価格（デフォルト: 0.0） |
| unit_cost | float | - | 原価（デフォルト: 0.0） |
| tax_code | string | - | 税コード |
| item_details | array[string] | - | 追加情報リスト（文字列配列） |
| image_urls | array[string] | - | 商品画像URL |
| is_discount_restricted | boolean | - | 割引制限フラグ（デフォルト: false） |
| is_deleted | boolean | - | 論理削除フラグ（デフォルト: false） |

**インデックス:**
- ユニーク: (tenant_id, item_code)
- category_code
- tax_code

### 3. ItemStoreMasterDocument（商品店舗別マスター）

店舗固有の商品情報（価格等）を管理するドキュメント。

**コレクション名:** `master_item_store`

**継承:** `BaseDocumentModel`

**フィールド定義:**

| フィールド名 | 型 | 必須 | 説明 |
|------------|------|----------|-------------|
| tenant_id | string | ✓ | テナント識別子 |
| store_code | string | ✓ | 店舗コード |
| item_code | string | ✓ | 商品コード |
| store_price | float | - | 店舗別価格 |

**インデックス:**
- ユニーク: (tenant_id, store_code, item_code)

### 4. ItemBookMasterDocument（商品ブックマスター）

POS画面のUI階層（カテゴリー/タブ/ボタン）を管理するドキュメント。

**コレクション名:** `master_item_book`

**継承:** `BaseDocumentModel`

**フィールド定義:**

| フィールド名 | 型 | 必須 | 説明 |
|------------|------|----------|-------------|
| tenant_id | string | ✓ | テナント識別子 |
| item_book_id | string | ✓ | 商品ブックID |
| title | string | ✓ | タイトル |
| categories | array[ItemBookCategory] | - | カテゴリーリスト |

**ItemBookCategoryサブドキュメント:**

| フィールド名 | 型 | 必須 | 説明 |
|------------|------|----------|-------------|
| category_number | integer | ✓ | カテゴリー番号 |
| title | string | ✓ | カテゴリータイトル |
| color | string | - | 背景色 |
| tabs | array[ItemBookTab] | - | タブリスト |

**ItemBookTabサブドキュメント:**

| フィールド名 | 型 | 必須 | 説明 |
|------------|------|----------|-------------|
| tab_number | integer | ✓ | タブ番号 |
| title | string | ✓ | タブタイトル |
| color | string | - | 背景色 |
| buttons | array[ItemBookButton] | - | ボタンリスト |

**ItemBookButtonサブドキュメント:**

| フィールド名 | 型 | 必須 | 説明 |
|------------|------|----------|-------------|
| pos_x | integer | - | X座標位置 |
| pos_y | integer | - | Y座標位置 |
| size | ButtonSize | - | ボタンサイズ（Single/DoubleWidth/DoubleHeight/Quad） |
| item_code | string | - | 商品コード |
| color_text | string | - | ボタンテキスト色 |
| image_url | string | - | ボタン画像URL |
| unit_price | float | - | 商品価格（動的取得、保存されない） |
| description | string | - | 商品説明（動的取得、保存されない） |

**注:** `unit_price` と `description` は保存されず、書き込みの要求でも受け付けません（送られても無視します）。値が入るのは `GET .../item_books/{item_book_id}/detail` だけで、商品マスターから取得します（店舗の売価があればそちら）。ほかの経路では常に null です。`/detail` でも、商品マスターにない商品のボタンは null になります。

**インデックス:**
- ユニーク: (tenant_id, item_book_id)

### 5. PaymentMasterDocument（支払方法マスター）

利用可能な支払方法と制約を管理するドキュメント。

**コレクション名:** `master_payment`

**継承:** `AbstractDocument`

**フィールド定義:**

| フィールド名 | 型 | 必須 | 説明 |
|------------|------|----------|-------------|
| tenant_id | string | - | テナント識別子 |
| payment_code | string | - | 支払方法コード |
| description | string | - | 説明 |
| limit_amount | float | - | 上限金額（デフォルト: 0.0 = 上限なし） |
| can_refund | boolean | - | 返金可能フラグ（デフォルト: true） |
| can_deposit_over | boolean | - | 預り金超過可能フラグ（デフォルト: false） |
| can_change | boolean | - | お釣り可能フラグ（デフォルト: false） |
| is_active | boolean | - | 有効フラグ（デフォルト: true） |
| variants | PaymentVariant[] | - | 支払方法のサブコード（派生）の一覧（デフォルト: 空） |

**インデックス:**
- ユニーク: (tenant_id, payment_code)

**PaymentVariant（内包）:** 支払方法の中での支払の分類（キャッシュレスの下のカードブランドなど、issue #311）。サブコードは識別だけを持ち、挙動は支払方法が持つ。

| フィールド名 | 型 | 必須 | 説明 |
|------------|------|----------|-------------|
| variant_code | string | ✓ | 自由形式（`^[A-Za-z0-9_-]{1,20}$`、大文字・小文字を区別）。支払方法の中で一意。変更不可 |
| name | string | ✓ | 名前。サブコードで記帳した支払行の名前になる |
| is_active | boolean | - | 停止中のサブコードは新しい支払を受けない（デフォルト: true） |
| created_at / updated_at | datetime | - | 登録・最終更新の日時 |

サブコードは `/tenants/{tenant_id}/payments/{payment_code}/variants` で登録・変更し、削除しない（使わなくなったら停止する）。支払方法の更新はサブコードを保ち、支払方法の削除でサブコードも消える。支払方法の中の一意性は索引ではなく、条件付きの 1 回の更新で守る。

**配備の順序:** サブコードの登録は、commons・cart・report をサブコードを扱う版へ配備した後に行う。古い cart はサブコードを無視し、サブコードなしで記帳する。cart は支払マスタをキャッシュする（既定 600 秒）。変更をすぐに効かせるときは cart の `DELETE /api/v1/cache/master-data?namespace=payment_master`（特権の呼び出し元のみ）を使う。

**cart での適用:**

| 設定 | 支払い | 返品 |
|------|--------|------|
| `can_deposit_over` が false | 残額を超える預かりは拒否（403004） | - |
| `can_deposit_over` が true、`can_change` が true | 残額までを充当し、超過分をお釣りにする | - |
| `can_deposit_over` が true、`can_change` が false | 残額までを充当し、超過分は預かりとして行に残す。お釣りは出さない | - |
| `limit_amount` が 0 より大きい | 1 つのカートでその支払方法が充当する額（行の合計）が上限を超えると拒否（403017） | その支払方法での返金額が上限を超えると拒否（403015） |
| `can_refund` が false | - | その支払方法では返金できない（403014） |

`limit_amount` が 0 以下のときは上限なしです。取消は元の支払いをそのまま戻すため、確かめません。通常は、現金で `can_deposit_over` と `can_change` を true にし、キャッシュレスでは false にします。

**cart でのサブコードの扱い（issue #311）:** 支払はサブコードを指定できる。指定したサブコードはその支払方法の有効なサブコードでなければならない（無い 403018・停止中 403019）。指定しないとき、有効なサブコードが 1 件ならそれ、2 件以上なら拒否（403020）、0 件ならサブコードなしで記帳する。取消は売上時の支払種別（支払方法とサブコード）を売上時の金額で指定する。返品は売上時の支払種別（売上時の金額まで、超えると 403022）か現金（`01`）で返金し、それ以外は拒否する（403021）。

### 6. SettingsMasterDocument（設定マスター）

階層的なシステム設定を管理するドキュメント。

**コレクション名:** `master_settings`

**継承:** `BaseDocumentModel`

**フィールド定義:**

| フィールド名 | 型 | 必須 | 説明 |
|------------|------|----------|-------------|
| tenant_id | string | ✓ | テナント識別子 |
| name | string | ✓ | 設定名 |
| default_value | string | ✓ | デフォルト値 |
| values | array[SettingsValue] | - | スコープ別設定値 |

**SettingsValueサブドキュメント:**

| フィールド名 | 型 | 必須 | 説明 |
|------------|------|----------|-------------|
| store_code | string | - | 店舗コード（店舗スコープ） |
| terminal_no | integer | - | 端末番号（端末スコープ） |
| value | string | ✓ | 設定値 |

**設定解決優先順位:**
1. 端末レベル（最優先）
2. 店舗レベル
3. グローバル（デフォルト値）
4. レコードが1件も無い場合、利用側サービス自身の設定値

手順 4 は API からは見えない（エンドポイントは、サービスが実際に使う値ではなく 404 を返す）。そのためテナント初期化時に、**POS 端末が読む必要のある設定**（`RECEIPT_NO_START_VALUE` / `RECEIPT_NO_END_VALUE`、issue #174）を既定値でシードし、これらの取得が必ず応答するようにしている。シードは insert-if-absent で、テナント初期化を再実行しても運用者が設定した値を上書きしない。なお一度シードすると値は明示的なレコードになるため、後からサービスの既定値を変更しても新規テナントにしか反映されない。

シードする値は、シップされた定数ではなく **master-data 自身の環境**（`.env` / 環境変数）から解決する。シードされたレコードはサービス自身の設定より優先されるため、環境変数でレンジを変更している配備では master-data にも同じ変数を設定するか、テナント設定を直接登録する必要がある。そうしないと、シードによってシップ既定値が設定値より優先されてしまう。

**インデックス:**
- ユニーク: (tenant_id, name)

### 7. CategoryMasterDocument（カテゴリーマスター）

商品カテゴリーを管理するドキュメント。

**コレクション名:** `master_category`

**継承:** `BaseDocumentModel`

**フィールド定義:**

| フィールド名 | 型 | 必須 | 説明 |
|------------|------|----------|-------------|
| tenant_id | string | ✓ | テナント識別子 |
| category_code | string | ✓ | カテゴリーコード |
| description | string | ✓ | カテゴリー説明 |
| description_short | string | - | 短縮説明 |
| tax_code | string | - | デフォルト税コード |

**インデックス:**
- ユニーク: (tenant_id, category_code)
- tax_code

### 8. TaxMasterDocument（税金マスター）

税率と計算ルールを管理するドキュメント。

**コレクション名:** `master_tax`

**継承:** `AbstractDocument`

**フィールド定義:**

| フィールド名 | 型 | 必須 | 説明 |
|------------|------|----------|-------------|
| tax_code | string | - | 税コード |
| tax_type | string | - | 税タイプ（sales/vat等） |
| tax_name | string | - | 税名称 |
| rate | float | - | 税率（デフォルト: 0.0、例: 0.10 = 10%） |
| round_digit | integer | - | 丸め桁数（デフォルト: 0） |
| round_method | string | - | 丸め方法（up/down/nearest） |

**注:** 税マスターはテナント横断で共有されるため、`tenant_id`フィールドを持ちません。

**インデックス:**
- tax_code (unique)

## APIリクエスト/レスポンススキーマ

すべてのスキーマは`BaseSchemaModel`を継承し、snake_caseからcamelCaseへの自動変換を提供します。

### スタッフ管理スキーマ

#### StaffCreateRequest
新規スタッフ作成リクエスト。

| フィールド名（JSON） | 型 | 必須 | 説明 |
|-------------------|------|----------|-------------|
| staffId | string | ✓ | スタッフID |
| name | string | ✓ | スタッフ名 |
| pin | string | ✓ | 認証PIN |
| roles | array[string] | - | 役割リスト |

#### StaffResponse
スタッフ情報レスポンス。

| フィールド名（JSON） | 型 | 説明 |
|-------------------|------|-------------|
| staffId | string | スタッフID |
| name | string | スタッフ名 |
| pin | string | マスク表示（"***"） |
| roles | array[string] | 役割リスト |

### 商品管理スキーマ

#### ItemCommonCreateRequest
商品作成リクエスト。

| フィールド名（JSON） | 型 | 必須 | 説明 |
|-------------------|------|----------|-------------|
| itemCode | string | ✓ | 商品コード |
| description | string | ✓ | 商品説明 |
| shortDescription | string | - | 短縮説明 |
| detailDescription | string | - | 詳細説明 |
| categoryCode | string | - | カテゴリーコード |
| unitPrice | float | - | 販売価格 |
| unitCost | float | - | 原価 |
| taxCode | string | - | 税コード |
| itemDetails | array[object] | - | 追加情報 |
| imageUrls | array[string] | - | 画像URL |
| isDiscountRestricted | boolean | - | 割引制限 |

#### ItemStoreCreateRequest
店舗別価格設定リクエスト。

| フィールド名（JSON） | 型 | 必須 | 説明 |
|-------------------|------|----------|-------------|
| storeCode | string | ✓ | 店舗コード |
| itemCode | string | ✓ | 商品コード |
| storePrice | float | ✓ | 店舗別価格 |

### 支払方法スキーマ

#### PaymentResponse
支払方法レスポンス。

| フィールド名（JSON） | 型 | 説明 |
|-------------------|------|-------------|
| paymentCode | string | 支払方法コード |
| description | string | 説明 |
| limitAmount | float | 上限金額 |
| canRefund | boolean | 返金可能フラグ |
| canDepositOver | boolean | 預り金超過可能フラグ |
| canChange | boolean | お釣り可能フラグ |
| variants | PaymentVariantResponse[] | サブコードの一覧（コードの昇順、停止中も含む） |

#### PaymentVariantResponse
サブコードのレスポンス（issue #311）。

| フィールド名（JSON） | 型 | 説明 |
|-------------------|------|-------------|
| variantCode | string | サブコード |
| name | string | 名前 |
| isActive | boolean | 有効フラグ |
| entryDatetime | string | 登録日時 |
| lastUpdateDatetime | string | 最終更新日時（変更されるまで null） |

### 設定管理スキーマ

#### SettingValueResponse
設定値取得レスポンス。

| フィールド名（JSON） | 型 | 説明 |
|-------------------|------|-------------|
| name | string | 設定名 |
| value | string | 解決された設定値 |
| scope | string | 適用スコープ（global/store/terminal） |

## データ関係

### 商品データ階層
```
ItemCommonMasterDocument（基本情報）
    ↓
ItemStoreMasterDocument（店舗別上書き）
    ↓
最終的な商品情報（マージ結果）
```

### 商品ブック階層
```
ItemBookMasterDocument
  └── categories[]
        └── tabs[]
              └── buttons[] → ItemCommonMasterDocument（item_code参照）
```

### 設定解決階層
```
SettingsMasterDocument
  ├── default_value（グローバル）
  └── values[]
        ├── store_code指定（店舗レベル）
        └── store_code + terminal_no指定（端末レベル）
```

## マルチテナント実装

1. **データベース分離:** `db_master_{tenant_id}`形式でテナント別DB
2. **認証連携:** JWTトークンまたはAPIキーによる認証
3. **データアクセス:** 全ての操作でテナントIDを検証

## パフォーマンス最適化

1. **インデックス戦略:** 頻繁に検索されるフィールドにインデックス設定
2. **階層的データ:** 商品ブックの入れ子構造で結合操作を削減
3. **設定キャッシュ:** 設定値の解決結果をキャッシュ可能

## セキュリティ

1. **PIN管理:** スタッフPINはbcryptでハッシュ化。導入前に保存されたPINは、最初に照合が成功したときにハッシュ化する
2. **API認証:** JWT/APIキーによる認証必須
3. **監査ログ:** created_at/updated_atによる変更追跡