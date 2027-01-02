# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
from abc import ABC, abstractmethod
from logging import getLogger

logger = getLogger(__name__)


class AbstractSalesPromo(ABC):
    """
    Abstract base class for sales promotion strategies.

    This class serves as an interface for different sales promotion implementations.
    Each promotion strategy must implement the apply method to define how
    the promotion is applied to a cart.
    """

    def __init__(self) -> None:
        """Initialize the sales promotion strategy."""
        pass

    def configure(self, tenant_id: str, terminal_info) -> None:
        """Override to set up plugin-specific repositories using shared infrastructure."""
        pass

    @property
    def execution_phase(self) -> str:
        """Execution phase: 'line_item' (before subtotal) or 'subtotal' (after subtotal).

        Override in subclass to change phase. Default is 'line_item'.
        """
        return "line_item"

    @property
    def promotion_type(self) -> str | None:
        """The promotion_type this plugin applies, named to the register when it fails.

        Override in subclass. Default is None (not named).
        """
        return None

    @abstractmethod
    async def apply(self, cart_doc, promotions: list = None):
        """
        Apply the sales promotion to a cart.

        Raising leaves the sale without this plugin's promotion: the caller puts
        the cart back as it was before the call and reports the failure in
        promotion_failures. A plugin that can go on without one promotion adds
        that one to promotion_failures itself. cart_doc.masters is not put
        back, so do not change it.

        Args:
            cart_doc: The cart document to apply the promotion to
            promotions: List of active promotion master documents (from ReferenceMasters)

        Returns:
            Updated cart document with the promotion applied
        """
        pass
