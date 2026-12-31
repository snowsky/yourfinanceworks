import { toast } from 'sonner';

// API base URL comes from env var. Set VITE_API_URL in your environment.
// When running in containers, use nginx proxy on port 8080
export const API_BASE_URL = import.meta.env.VITE_API_URL || '/api/v1';

// Generic API request function with error handling
export async function apiRequest<T>(
  url: string,
  options: RequestInit = {},
  config: { isLogin?: boolean; skipTenant?: boolean } = {}
): Promise<T> {
  try {
    // Resolve tenant ID from selected tenant or user's default
    let tenantId: string | undefined = undefined;
    try {
      const selectedTenantId = localStorage.getItem('selected_tenant_id');
      if (selectedTenantId) {
        tenantId = selectedTenantId;
      } else {
        const userStr = localStorage.getItem('user');
        if (userStr) {
          const user = JSON.parse(userStr);
          if (user && user.tenant_id) {
            tenantId = String(user.tenant_id);
          }
        }
      }
    } catch (e) {
      console.error('Error parsing user for tenantId:', e);
    }

    const requestUrl = url.startsWith('http') ? url : `${API_BASE_URL}${url}`;
    let extraHeaders: Record<string, string> = {};
    if (options.headers) {
      if (options.headers instanceof Headers) {
        options.headers.forEach((value, key) => { extraHeaders[key] = value; });
      } else if (typeof options.headers === 'object' && !Array.isArray(options.headers)) {
        extraHeaders = options.headers as Record<string, string>;
      }
    }
    const headers: Record<string, string> = { ...extraHeaders };

    // Only set Content-Type for non-FormData requests
    if (!(options.body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
    }
    if (!config.skipTenant && tenantId) {
      const numericTenantId = parseInt(tenantId, 10);
      if (!isNaN(numericTenantId)) {
        headers['X-Tenant-ID'] = numericTenantId.toString();
      }
    }
    const response = await fetch(requestUrl, {
      ...options,
      headers,
      credentials: 'include',
    });

    // Log the raw response text for debugging
    const responseText = await response.text();

    if (!response.ok) {
      // Try to parse error response
      let errorData;
      try {
        errorData = JSON.parse(responseText);
      } catch (e) {
        // If JSON parsing fails, use status text
        throw new Error(`Error: ${response.status} ${response.statusText}`);
      }

      // Surface plugin cross-access approval requests to the UI layer.
      if (
        response.status === 428 &&
        errorData?.detail &&
        typeof errorData.detail === 'object' &&
        errorData.detail.error_code === 'PLUGIN_ACCESS_APPROVAL_REQUIRED'
      ) {
        window.dispatchEvent(new CustomEvent('plugin-access-approval-required', {
          detail: errorData.detail,
        }));
      }

      // Handle authentication errors
      if (!config.isLogin && response.status === 401) {
        // Don't log out for super-admin or plugin endpoints - they might fail for other reasons
        // ALSO: Never redirect if we are currently on a public plugin portal page (/p/*)
        const isPublicPortal = window.location.pathname.startsWith('/p/')
          || window.location.pathname.startsWith('/portal/')
          || window.location.pathname.startsWith('/shared/');
        
        if (!requestUrl.includes('/super-admin/') && !requestUrl.includes('/plugins/') && !isPublicPortal) {
          // Session expired — clear local user data and redirect to login
          localStorage.removeItem('user');
          localStorage.removeItem('selected_tenant_id');
          // Show toast and redirect to login only if not already on login page
          if (!window.location.pathname.includes('/login')) {
            toast.error('Session expired. Please log in again.');
            setTimeout(() => window.location.replace('/login'), 100);
          }
          throw new Error('Authentication failed. Please log in again.');
        } else {
          // For super-admin, plugin endpoints, or public portal: just throw the error without redirecting
          throw new Error(errorData.detail || 'Authentication failed');
        }
      }

      // Handle 403 (forbidden) errors - could be permission or tenant context issues
      if (response.status === 403) {
        // Check if it's a tenant context error (but not for super-admin or plugin endpoints)
        // ALSO: Never redirect if we are currently on a public plugin portal page (/p/*)
        const isPublicPortal = window.location.pathname.startsWith('/p/')
          || window.location.pathname.startsWith('/portal/')
          || window.location.pathname.startsWith('/shared/');

        if (!requestUrl.includes('/super-admin/') && !requestUrl.includes('/plugins/') && !isPublicPortal && errorData.detail && errorData.detail.includes('Tenant context required')) {
          // This is a session/tenant context issue - log out the user
          localStorage.removeItem('user');
          localStorage.removeItem('selected_tenant_id');
          toast.error('Session expired. Please log in again.');
          window.location.replace('/login');
          throw new Error('Session expired. Please log in again.');
        } else {
          // User is authenticated but lacks permissions - don't log out
          throw new Error(errorData.detail || 'Access denied. You do not have permission to access this resource.');
        }
      }

      // Handle 400 errors that might be tenant context issues
      if (response.status === 400 && errorData.detail && typeof errorData.detail === 'string' && errorData.detail.includes('Tenant context required')) {
        // This is a session/tenant context issue - log out the user (but not for super-admin or plugin endpoints)
        // ALSO: Never redirect if we are currently on a public plugin portal page (/p/*)
        const isPublicPortal = window.location.pathname.startsWith('/p/')
          || window.location.pathname.startsWith('/portal/')
          || window.location.pathname.startsWith('/shared/');

        if (!requestUrl.includes('/super-admin/') && !requestUrl.includes('/plugins/') && !isPublicPortal) {
          localStorage.removeItem('user');
          localStorage.removeItem('selected_tenant_id');
          toast.error('Session expired. Please log in again.');
          window.location.replace('/login');
          throw new Error('Session expired. Please log in again.');
        } else {
          // For super-admin, plugin endpoints, or public portal: just throw the error
          throw new Error(errorData.detail || 'Request failed');
        }
      }

      // Determine error message
      let errorMessage = `Error: ${response.status} ${response.statusText}`;

      // Better handle validation errors (422)
      if (response.status === 422 && errorData.detail) {
        // Format validation errors nicely
        if (Array.isArray(errorData.detail)) {
          // Format validation errors from FastAPI
          const errorMessages = errorData.detail.map((err: any) => {
            const field = err.loc.slice(1).join('.');
            return `${field}: ${err.msg}`;
          }).join('; ');

          console.error('Validation error:', errorMessages);
          errorMessage = `Validation error: ${errorMessages}`;
        } else if (typeof errorData.detail === 'object' && errorData.detail !== null) {
          // Handle object error details (e.g., {error: "CODE", message: "text"})
          const message = errorData.detail.message || errorData.detail.error || JSON.stringify(errorData.detail);
          console.error('API error:', errorData.detail);
          errorMessage = message;
        } else {
          // Handle string error details
          console.error('API error:', errorData.detail);
          errorMessage = String(errorData.detail);
        }
      }
      // Handle other errors with object details
      else if (errorData.detail) {
        if (typeof errorData.detail === 'string') {
          errorMessage = errorData.detail;
        } else if (Array.isArray(errorData.detail)) {
          // Handle FastAPI validation errors format
          const validationError = errorData.detail[0];
          if (validationError?.msg) {
            // Extract the actual error message from "Value error, Organization name must be at least 2 characters long"
            errorMessage = validationError.msg.replace('Value error, ', '');
          } else if (validationError?.ctx?.error) {
            errorMessage = validationError.ctx.error;
          } else {
            errorMessage = JSON.stringify(validationError);
          }
        } else if (typeof errorData.detail === 'object' && errorData.detail !== null) {
          // Handle object error details (e.g., {error: "CODE", message: "text"})
          errorMessage = errorData.detail.message || errorData.detail.error || JSON.stringify(errorData.detail);
        } else {
          errorMessage = String(errorData.detail);
        }
      }

      // Throw error with status and response properties
      const error = new Error(errorMessage) as any;
      error.status = response.status;
      // A list of validation problems is not text; callers show `detail` as text, which crashed the page.
      const problems = Array.isArray(errorData.detail) ? errorData.detail : null;
      if (problems) error.fieldErrors = problems;
      error.response = { status: response.status, data: problems ? { ...errorData, detail: errorMessage } : errorData };
      throw error;
    }

    // For DELETE requests with 204 No Content
    if (response.status === 204) {
      return {} as T;
    }

    // Parse the response text as JSON
    let responseData;
    try {
      responseData = JSON.parse(responseText) as T;
    } catch (e) {
      throw new Error('Invalid JSON response from server');
    }

    return responseData;
  } catch (error) {
    console.error('API request failed:', error);
    // const errorMessage = error instanceof Error ? error.message : 'Unknown error';
    // toast.error(`Request failed: ${errorMessage}`);
    throw error;
  }
}

// Helper to get i18n error message from backend error code
export function getErrorMessage(error: any, t: (key: string) => string): string {
  // Check if the error message is a known error code
  if (error?.message) {
    const code = error.message;
    // Try to map to i18n error code
    const i18nMsg = t(`errors.${code}`);
    if (i18nMsg && i18nMsg !== `errors.${code}`) {
      return i18nMsg;
    }
    // Fallback to the original error message if no translation is found
    return code;
  }
  // Fallback to generic error
  return t('errors.unknown_error');
}

// Shared helper — resolves tenant ID from localStorage without duplicating the IIFE everywhere
export function getTenantId(): string | undefined {
  const selected = localStorage.getItem('selected_tenant_id');
  if (selected) return selected;
  try {
    const user = JSON.parse(localStorage.getItem('user') || '{}');
    return user.tenant_id?.toString();
  } catch {
    return undefined;
  }
}

export interface CsvExportDownload {
  blob: Blob;
  filename: string;
}

/** A readable message from an export error body (JSON `detail`, never raw HTML/JSON). */
export function exportErrorMessage(body: string, status: number): string {
  const fallback = `Failed to export CSV (HTTP ${status})`;
  try {
    const detail = JSON.parse(body)?.detail;
    if (typeof detail === 'string' && detail) return detail;
    if (Array.isArray(detail)) {
      const parts = detail.map((d) => (typeof d?.msg === 'string' ? d.msg : '')).filter(Boolean);
      if (parts.length) return parts.join('; ');
    }
    if (detail && typeof detail.message === 'string') return detail.message;
  } catch {
    // Not JSON (for example a proxy error page): use the generic message.
  }
  return fallback;
}

export const downloadCsvExport = async (
  endpoint: string,
  params: Record<string, string | number | boolean | undefined>
): Promise<CsvExportDownload> => {
  const tenantId = getTenantId();

  const searchParams = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return;
    searchParams.set(key, String(value));
  });

  const headers: Record<string, string> = {};
  if (tenantId) headers['X-Tenant-ID'] = tenantId;

  const queryString = searchParams.toString();
  const response = await fetch(
    `${API_BASE_URL}${endpoint}${queryString ? `?${queryString}` : ''}`,
    { method: 'GET', headers, credentials: 'include' }
  );

  if (!response.ok) {
    if (response.status === 401 && !window.location.pathname.includes('/login')) {
      localStorage.removeItem('user');
      localStorage.removeItem('selected_tenant_id');
      toast.error('Session expired. Please log in again.');
      setTimeout(() => window.location.replace('/login'), 100);
    }
    throw new Error(exportErrorMessage(await response.text(), response.status));
  }

  const contentDisposition = response.headers.get('content-disposition') || '';
  let filename = 'export.csv';
  const filenameMatch = contentDisposition.match(/filename\*=UTF-8''([^;]+)|filename="?([^";]+)"?/i);
  if (filenameMatch) {
    filename = decodeURIComponent((filenameMatch[1] || filenameMatch[2] || '').trim()) || filename;
  }

  const blob = await response.blob();
  return { blob, filename };
};

/** File name from a Content-Disposition header (RFC 6266 `filename*` first, then `filename`). */
export function filenameFromContentDisposition(header: string | null): string | undefined {
  if (!header) return undefined;
  const extended = /filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)/.exec(header);
  if (extended) {
    try {
      const decoded = decodeURIComponent(extended[1].trim().replace(/^"|"$/g, '')).split(/[\\/]/).pop();
      if (decoded) return decoded;
    } catch { /* fall through */ }
  }
  const plain = /filename\s*=\s*("((?:[^"\\]|\\.)*)"|[^;]+)/.exec(header);
  if (!plain) return undefined;
  const value = plain[2] !== undefined ? plain[2].replace(/\\(.)/g, '$1') : plain[1].trim();
  // never let a header choose a path
  const name = value.split(/[\\/]/).pop();
  return name || undefined;
}

// Types a browser can show from a blob: URL without running script in our origin.
const RENDERABLE_BLOB_TYPES = new Set(['image/jpeg', 'image/png', 'image/gif', 'image/webp', 'application/pdf']);

/**
 * A copy of `blob` that can only render if it is an image or PDF.
 * blob: URLs run in the app's origin, so an uploaded SVG/HTML opened from one
 * could run script with the user's session; anything else becomes a download.
 */
export function inertBlob(blob: Blob, contentType?: string | null): Blob {
  const type = (contentType || blob.type || '').split(';')[0].trim().toLowerCase();
  if (RENDERABLE_BLOB_TYPES.has(type)) return blob.type === type ? blob : new Blob([blob], { type });
  return new Blob([blob], { type: 'application/octet-stream' });
}

/** Save a blob under `filename` via a temporary link. */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

/** `{ 'X-Tenant-ID': … }` for the organization being worked in, for raw fetch() calls. */
export function tenantHeaders(): Record<string, string> {
  const tenantId = getTenantId();
  return tenantId ? { 'X-Tenant-ID': tenantId } : {};
}
