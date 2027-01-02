# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
from typing import Optional
from app.models.documents.abstract_document import AbstractDocument


class TaxMasterDocument(AbstractDocument):
    """
    Document class representing tax configuration in the master data system.

    This class defines the attributes of tax rules that can be applied to items
    and transactions. It includes information about tax rates, calculation methods,
    and rounding rules necessary for accurate tax computation.
    """

    tax_code: Optional[str] = None  # Unique code identifying this tax rule
    tax_type: Optional[str] = None  # External (added to the price), Internal (included) or Exempt
    tax_name: Optional[str] = None  # Display name of the tax
    rate: Optional[float] = 0.0  # Tax rate in percent (10.0 = 10%)
    round_digit: Optional[int] = 0  # Decimal places kept: 1 = one tenth of a yen; 0 or any negative value = whole yen
    round_method: Optional[str] = None  # Floor, Round (half up) or Ceil; any other value = no rounding
