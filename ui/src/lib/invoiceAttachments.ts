/** What the attachment endpoint accepts (api/core/routers/invoices/attachments.py). */
export const ATTACHMENT_ACCEPT = ".pdf,.doc,.docx,.jpg,.jpeg,.png";
const MAX_BYTES = 10 * 1024 * 1024;

/** Translation key for why a file would be refused, or null when it is fine. */
export function attachmentProblem(file: File, accept: string = ATTACHMENT_ACCEPT): string | null {
  const name = file.name.toLowerCase();
  if (!accept.split(",").some((ext) => name.endsWith(ext))) {
    return accept === ".pdf" ? "invoices.please_select_pdf_file" : "invoices.attachment_wrong_type";
  }
  return file.size > MAX_BYTES ? "invoices.attachment_too_large" : null;
}
