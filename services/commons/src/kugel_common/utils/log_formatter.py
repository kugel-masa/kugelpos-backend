# Copyright 2026 masa@kugel
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""
One log record, one line (issue #305).

Log messages quote request values: search keywords, codes from the path, whole
bodies. A value with a line break in it wrote what looked like a record of its
own, so anyone who could send a request could forge log lines. Escaping where
the line is written covers every message, whichever call logged the value.

Used by each service's logging.conf as the formatters' ``class``.
"""
import logging

# Control characters (tab aside) and the Unicode line separators, each as the
# escape Python would print for it
_ESCAPES = {
    code: chr(code).encode("unicode_escape").decode("ascii")
    for code in (*range(0x00, 0x20), *range(0x7F, 0xA0), 0x2028, 0x2029)
    if code != 0x09
}


def _indent(text: str) -> str:
    return "\n".join("\t" + line.translate(_ESCAPES) for line in text.split("\n"))


class SingleLineFormatter(logging.Formatter):
    """
    A Formatter that writes the message's control characters as escapes.

    A traceback keeps its lines, each indented by a tab: an exception's text can
    quote a request value too, and no record of ours starts with a tab.
    """

    def formatMessage(self, record: logging.LogRecord) -> str:
        return super().formatMessage(record).translate(_ESCAPES)

    def formatException(self, ei) -> str:
        return _indent(super().formatException(ei))

    def formatStack(self, stack_info: str) -> str:
        return _indent(super().formatStack(stack_info))
