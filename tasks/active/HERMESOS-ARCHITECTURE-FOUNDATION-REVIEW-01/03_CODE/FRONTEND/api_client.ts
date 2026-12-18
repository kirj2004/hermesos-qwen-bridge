import { API_CONFIG, getEndpointUrl } from './env';

interface RequestOptions extends RequestInit {
  params?: Record<string, string>;
}

/**
 * Ключи сессии, которые пишет authFetch (lib/api/endpoints.ts).
 * Держим их здесь же, чтобы 401 в этом клиенте чистил ту же сессию,
 * а не оставлял «мёртвый» токен в localStorage.
 */
const SESSION_KEYS = ['token', 'access_token', 'refresh_token', 'token_expires_at'] as const;

/** Эндпоинты, где 401 — это неверный пароль, а не истёкшая сессия. */
const AUTH_PATHS = ['/api/auth/login', '/api/auth/register', '/api/auth/refresh'];

/** Ошибка API с HTTP-статусом — чтобы UI мог реагировать точечно. */
export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(message: string, status: number, detail?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

function isAuthPath(path: string): boolean {
  return AUTH_PATHS.some((p) => path.startsWith(p));
}

function clearSession(): void {
  if (typeof window === 'undefined') return;
  SESSION_KEYS.forEach((key) => localStorage.removeItem(key));
}

/**
 * Редирект на логин. Возврат на текущую страницу не нужен: /login
 * не читает ?next=, поэтому не плодим мёртвый параметр.
 */
function redirectToLogin(): void {
  if (typeof window === 'undefined') return;
  // Guard от бесконечного редиректа: если уже на /login или /signup — не редиректить
  const path = window.location.pathname;
  if (path.startsWith('/login') || path.startsWith('/signup')) return;
  window.location.href = '/login';
}

/** Человекочитаемый текст вместо «HTTP 500» и сырого JSON в UI. */
function humanizeStatus(status: number): string {
  if (status === 401) return 'Сессия истекла. Войдите снова.';
  if (status === 403) return 'Нет доступа к этому разделу.';
  if (status === 404) return 'Данные не найдены.';
  if (status === 429) return 'Слишком много запросов. Попробуйте через минуту.';
  if (status >= 500) return 'Сервер временно недоступен. Попробуйте через минуту — мы уже знаем о проблеме.';
  return `Ошибка запроса (${status}).`;
}

/**
 * Достаёт detail из тела ответа. Тело может быть не JSON
 * (HTML-страница nginx при 502), поэтому парсим защищённо.
 */
async function readErrorDetail(response: Response): Promise<unknown> {
  try {
    const body = await response.json();
    if (body && typeof body === 'object') {
      return (body as { detail?: unknown; message?: unknown }).detail ?? (body as { message?: unknown }).message;
    }
    return body;
  } catch {
    return undefined;
  }
}

class ApiClient {
  private baseUrl: string;
  private token: string | null = null;

  constructor() {
    this.baseUrl = API_CONFIG.baseUrl;
  }

  setToken(token: string) {
    this.token = token;
  }

  clearToken() {
    this.token = null;
  }

  async request<T>(path: string, options: RequestOptions = {}): Promise<T> {
    const { params, ...fetchOptions } = options;
    const url = new URL(getEndpointUrl(path), window.location.origin);

    if (params) {
      Object.entries(params).forEach(([key, value]) => {
        url.searchParams.set(key, value);
      });
    }

    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
      ...(fetchOptions.headers as Record<string, string>),
    };

    if (this.token) {
      headers['Authorization'] = `Bearer ${this.token}`;
    }

    const response = await fetch(url.toString(), {
      ...fetchOptions,
      headers,
      credentials: 'include',  // P2 security: httpOnly cookie для JWT
    });

    if (!response.ok) {
      const detail = await readErrorDetail(response);

      // 401 = истёкшая сессия. На /api/auth/* это неверный пароль,
      // там редирект не нужен — иначе получим цикл «логин → логин».
      if (response.status === 401 && !isAuthPath(path)) {
        clearSession();
        this.clearToken();
        redirectToLogin();
        throw new ApiError(humanizeStatus(401), 401, detail);
      }

      const fromServer = typeof detail === 'string' && detail.trim() ? detail : null;
      throw new ApiError(
        fromServer ?? humanizeStatus(response.status),
        response.status,
        detail,
      );
    }

    return response.json();
  }

  get<T>(path: string, options?: RequestOptions): Promise<T> {
    return this.request<T>(path, { ...options, method: 'GET' });
  }

  post<T>(path: string, body?: unknown, options?: RequestOptions): Promise<T> {
    return this.request<T>(path, {
      ...options,
      method: 'POST',
      body: body ? JSON.stringify(body) : undefined,
    });
  }

  put<T>(path: string, body?: unknown, options?: RequestOptions): Promise<T> {
    return this.request<T>(path, {
      ...options,
      method: 'PUT',
      body: body ? JSON.stringify(body) : undefined,
    });
  }

  delete<T>(path: string, options?: RequestOptions): Promise<T> {
    return this.request<T>(path, { ...options, method: 'DELETE' });
  }
}

export const apiClient = new ApiClient();
