"""
Document type classification for batch processing.

Uses filename heuristics first, then falls back to LangChain + LLM
classification when the filename is ambiguous.
"""

import logging
from pathlib import Path
from typing import List, Optional, Dict, Any

logger = logging.getLogger(__name__)

_DOCUMENT_TYPE_WORDS = {
    "invoice": "invoice",
    "expense": "expense",
    "receipt": "expense",
    "statement": "statement",
}


def _parse_document_type(reply: str) -> Optional[str]:
    """Return the first document-type word in the model's reply.

    Uses word order rather than substring priority, so a reply like
    "expense (a receipt, not an invoice)" is read as expense.
    """
    import re

    for word in re.findall(r"[a-z]+", (reply or "").lower()):
        if word.endswith("s"):
            word = word[:-1]
        if word in _DOCUMENT_TYPE_WORDS:
            return _DOCUMENT_TYPE_WORDS[word]
    return None


class BatchClassificationMixin:
    """Mixin providing document type detection and LLM-based classification."""

    DOCUMENT_TYPE_TOPICS = {
        'invoice': 'invoices_ocr',
        'expense': 'expense_ocr',
        'statement': 'bank_statements_ocr'
    }

    async def determine_document_type(
        self, filename: str, content: Optional[bytes] = None
    ) -> str:
        filename_lower = filename.lower()

        invoice_keywords = ['invoice', 'inv', 'bill']
        expense_keywords = ['expense', 'receipt', 'exp']
        statement_keywords = ['statement', 'bank', 'stmt']

        if any(keyword in filename_lower for keyword in invoice_keywords):
            doc_type = 'invoice'
        elif any(keyword in filename_lower for keyword in expense_keywords):
            doc_type = 'expense'
        elif any(keyword in filename_lower for keyword in statement_keywords):
            doc_type = 'statement'
        else:
            if content:
                try:
                    doc_type = await self._classify_with_langchain(filename, content)
                    logger.info(f"LangChain classified '{filename}' as '{doc_type}'")
                except Exception as e:
                    logger.warning(
                        f"LangChain classification failed for '{filename}': {e}. "
                        f"Defaulting to 'expense'"
                    )
                    doc_type = 'expense'
            else:
                logger.debug(
                    f"Filename '{filename}' is uncertain and no content available. "
                    f"Defaulting to 'expense'"
                )
                doc_type = 'expense'

        logger.debug(f"Determined document type '{doc_type}' for file: {filename}")
        return doc_type

    async def _classify_with_langchain(self, filename: str, content: bytes) -> str:
        import tempfile
        import os
        from pathlib import Path
        from commercial.ai.services.ai_config_service import AIConfigService

        ai_config = AIConfigService.get_ai_config(self.db, component="ocr", require_ocr=False)

        if not ai_config:
            logger.warning(
                "No AI configuration available for LangChain classification "
                "(neither from core.settings nor environment variables)"
            )
            raise Exception("No AI configuration available")

        file_ext = Path(filename).suffix.lower()
        temp_file = None
        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=file_ext) as tmp:
                tmp.write(content)
                temp_file = tmp.name

            documents = self._load_document_with_langchain(temp_file)
            if not documents:
                raise Exception("Failed to extract text from document")

            text_content = "\n\n".join([doc.page_content for doc in documents[:3]])[:2000]
            doc_type = await self._classify_text_with_llm(text_content, ai_config)
            return doc_type

        finally:
            if temp_file and os.path.exists(temp_file):
                try:
                    os.unlink(temp_file)
                except Exception:
                    pass

    def _load_document_with_langchain(self, file_path: str) -> List:
        try:
            from langchain_community.document_loaders import (
                PyPDFLoader,
                PyMuPDFLoader,
                CSVLoader,
            )
        except ImportError:
            logger.warning("LangChain not available for document loading")
            raise Exception("LangChain not available")

        file_ext = Path(file_path).suffix.lower()

        try:
            if file_ext == '.pdf':
                try:
                    loader = PyMuPDFLoader(file_path)
                except Exception:
                    loader = PyPDFLoader(file_path)
                documents = loader.load()
            elif file_ext == '.csv':
                loader = CSVLoader(file_path)
                documents = loader.load()
            else:
                logger.warning(f"Unsupported file type for text extraction: {file_ext}")
                return []

            return documents

        except Exception as e:
            logger.error(f"Failed to load document with LangChain: {e}")
            raise

    async def _classify_text_with_llm(
        self, text: str, ai_config: Dict[str, Any]
    ) -> str:
        from core.utils.llm_structured import text_completion

        provider_name = ai_config.get("provider_name", "ollama")
        model_name = ai_config.get("model_name", "llama3.2-vision:11b")

        classification_prompt = f"""Analyze the following document text and classify it as one of these types:
- invoice: A document requesting payment for goods/services provided (bills, invoices, bills of sale)
- expense: A receipt or expense record showing a purchase or payment made (receipts, purchase records)
- statement: A bank or financial statement showing account transactions (bank statements, account summaries)

Document text (first 2000 characters):
{text[:2000]}

Respond with ONLY one word: invoice, expense, or statement. Do not include any explanation or additional text."""

        # text_completion adds the ollama/ prefix (previously missing, so every
        # Ollama call failed and fell back to 'expense'), num_ctx, and a
        # reasoning-model budget.
        reply = await text_completion(
            provider_name=provider_name,
            model_name=model_name,
            api_key=ai_config.get("api_key"),
            api_base=ai_config.get("provider_url"),
            messages=[{"role": "user", "content": classification_prompt}],
            max_tokens=10,
            temperature=0.0,
        )
        classification = _parse_document_type(reply)
        if classification is None:
            logger.warning(
                f"Unclear LLM classification: '{reply[:80]}'. Defaulting to 'expense'"
            )
            return 'expense'
        return classification
