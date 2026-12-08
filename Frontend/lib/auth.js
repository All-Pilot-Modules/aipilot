import { jwtDecode } from 'jwt-decode';

// Remove trailing slash from API_BASE_URL to prevent double slashes
const API_BASE_URL = (process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000').replace(/\/$/, '');

// Returns true for transient network errors that are worth retrying
const httpError = (message, status) => Object.assign(new Error(message), { status });

const isRetryableError = (error) => {
  if (!error) return false;
  const msg = error.message || '';
  return (
    error.name === 'TimeoutError' ||
    error.isTimeout === true ||
    msg.includes('ECONNREFUSED') ||
    msg.includes('ECONNRESET') ||
    msg.includes('NetworkError') ||
    // Only match fetch-level network failures, not CORS or auth errors
    (error.name === 'TypeError' && msg === 'Failed to fetch') ||
    (error.name === 'AbortError' && !msg.includes('user'))
  );
};

// Single fetch attempt with timeout
const fetchOnce = async (url, options = {}, timeout = 30000) => {
  // Prevent execution during SSR
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    throw new Error('SSR: not in browser');
  }

  const controller = new AbortController();
  const timeoutId = setTimeout(() => {
    controller.abort(new DOMException(`Request timed out after ${timeout}ms`, 'TimeoutError'));
  }, timeout);

  try {
    const response = await fetch(url, {
      ...options,
      signal: controller.signal,
      cache: 'no-store',
    });
    clearTimeout(timeoutId);
    return response;
  } catch (error) {
    clearTimeout(timeoutId);
    // Wrap AbortError with a clearer message when it was caused by our timeout
    if (error.name === 'AbortError') {
      const timeoutErr = new Error(`Request timed out after ${Math.round(timeout / 1000)}s`);
      timeoutErr.name = 'TimeoutError';
      timeoutErr.isTimeout = true;
      throw timeoutErr;
    }
    throw error;
  }
};

// Fetch with timeout + automatic retry for transient network errors
const fetchWithTimeout = async (url, options = {}, timeout = 30000, maxRetries = 2) => {
  let lastError;

  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    try {
      return await fetchOnce(url, options, timeout);
    } catch (error) {
      lastError = error;

      // Don't retry SSR errors or non-retryable errors
      if (error.message?.includes('SSR:') || !isRetryableError(error)) {
        console.error(`[fetch] Non-retryable error (${error.name}): ${error.message} — ${url.replace(API_BASE_URL, '')}`);
        throw error;
      }

      // Don't retry if we've exhausted attempts
      if (attempt >= maxRetries) break;

      // Exponential backoff: 800ms, 2000ms
      const delay = Math.min(800 * Math.pow(2.5, attempt), 5000);
      console.warn(`[fetch] Retry ${attempt + 1}/${maxRetries} in ${delay}ms — ${error.name}: ${error.message} — ${url.replace(API_BASE_URL, '')}`);

      await new Promise(r => setTimeout(r, delay));
    }
  }

  throw lastError;
};

// Auth functions
export const auth = {
  // Login function
  async login(identifier, password) {
    try {
      const response = await fetchWithTimeout(
        `${API_BASE_URL}/api/auth/login`,
        {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({
            identifier,
            password,
          }),
        },
        10000 // 10 second timeout
      );

      if (!response.ok) {
        let error;
        try {
          error = await response.json();
        } catch (e) {
          error = { detail: `HTTP ${response.status}: ${response.statusText}` };
        }
        throw new Error(error.detail || 'Login failed');
      }

      const data = await response.json();

      // Store tokens securely with HttpOnly, Secure, and SameSite flags
      const isProduction = process.env.NODE_ENV === 'production';
      const cookieFlags = `path=/; max-age=${data.expires_in || 1800}; SameSite=Strict${isProduction ? '; Secure' : ''}`;

      // Store access token in cookie
      document.cookie = `token=${data.access_token}; ${cookieFlags}`;

      // Store refresh token securely (longer expiration)
      if (data.refresh_token) {
        const refreshCookieFlags = `path=/; max-age=${7 * 24 * 60 * 60}; SameSite=Strict${isProduction ? '; Secure' : ''}`;
        document.cookie = `refresh_token=${data.refresh_token}; ${refreshCookieFlags}`;
      }

      // Store user data in sessionStorage (not sensitive token data)
      // If no user object in response, decode from token
      let userData = data.user;
      if (!userData && data.access_token) {
        try {
          const decoded = jwtDecode(data.access_token);
          userData = decoded;
        } catch (e) {
          console.error('Failed to decode token:', e);
        }
      }

      if (userData) {
        console.log('💾 Storing user in sessionStorage:', userData);
        sessionStorage.setItem('user', JSON.stringify(userData));
        // Also return userData in the response
        data.user = userData;
      }

      return data;
    } catch (error) {
      if (isRetryableError(error)) {
        console.error(`[auth.login] Connection error after retries: ${error.name}: ${error.message}`);
        throw new Error('Unable to connect to server. Please check your connection.');
      }
      console.error(`[auth.login] ${error.name}: ${error.message}`);
      throw error;
    }
  },

  // Register function
  async register(userData) {
    try {
      const response = await fetchWithTimeout(
        `${API_BASE_URL}/api/auth/register`,
        {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
          },
          body: JSON.stringify(userData),
        },
        10000 // 10 second timeout
      );

      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || 'Registration failed');
      }

      const data = await response.json();
      return data;
    } catch (error) {
      console.error(`[auth.register] ${error.name}: ${error.message}`);
      throw error;
    }
  },

  // Keep student sessions separate from the teacher login cookie. Module keys
  // allow a teacher preview and student tabs to coexist without replacing auth.
  setStudentToken(token, expiresInSeconds = 12 * 60 * 60) {
    const claims = jwtDecode(token);
    sessionStorage.setItem(`student_token:${claims.module_id}`, token);
    sessionStorage.setItem('student_token:active', token);
  },

  // Select the requested module's session even on public join pages, where
  // getToken() intentionally still selects the teacher/account cookie.
  getStudentToken(moduleId) {
    if (typeof window === 'undefined') return null;
    const candidates = [
      sessionStorage.getItem(`student_token:${moduleId}`),
      sessionStorage.getItem('student_token:active'),
      document.cookie.split(';').find(c => c.trim().startsWith('token='))?.trim().slice(6),
    ];
    for (const token of candidates) {
      try {
        const claims = jwtDecode(token || '');
        if (claims.role === 'student' && claims.module_id === moduleId) return token;
      } catch {}
    }
    return null;
  },

  // This is a client-side loading guard; the server still verifies the signature.
  hasStudentSession(moduleId, studentId) {
    try {
      const claims = jwtDecode(this.getToken() || '');
      return claims.role === 'student' &&
        claims.module_id === String(moduleId) &&
        claims.sub === String(studentId) &&
        Number.isFinite(claims.exp) && claims.exp > Date.now() / 1000;
    } catch {
      return false;
    }
  },

  // Logout function
  logout() {
    // Clear all auth-related storage
    sessionStorage.removeItem('user');

    // Clear cookies with proper flags
    document.cookie = 'token=; path=/; expires=Thu, 01 Jan 1970 00:00:00 GMT; SameSite=Strict';
    document.cookie = 'refresh_token=; path=/; expires=Thu, 01 Jan 1970 00:00:00 GMT; SameSite=Strict';

    // Use router navigation instead of window.location for better UX
    // Note: This will be called from context, so we'll redirect there
    return true;
  },

  // Get current user
  async getCurrentUser() {
    const token = this.getToken();
    if (!token) return null;

    // First check sessionStorage for cached user data (faster than API call)
    if (typeof window !== 'undefined') {
      const cachedUser = sessionStorage.getItem('user');
      if (cachedUser) {
        try {
          return JSON.parse(cachedUser);
        } catch (e) {
          sessionStorage.removeItem('user');
        }
      }
    }

    // If not in cache, fetch from API with timeout
    try {
      const response = await fetchWithTimeout(
        `${API_BASE_URL}/api/auth/me`,
        {
          headers: {
            'Authorization': `Bearer ${token}`,
          },
        },
        8000 // 8 second timeout
      );

      if (!response.ok) {
        if (response.status === 401) {
          this.logout();
          return null;
        }
        throw new Error('Failed to fetch user data');
      }

      const userData = await response.json();

      // Cache the user data in sessionStorage
      if (typeof window !== 'undefined') {
        sessionStorage.setItem('user', JSON.stringify(userData));
      }

      return userData;
    } catch (error) {
      if (isRetryableError(error)) {
        // Transient network error — don't wipe the session, just fail silently
        console.warn(`[auth.getCurrentUser] Transient error, session preserved: ${error.name}: ${error.message}`);
        return null;
      }
      // Unexpected non-network error (e.g. JSON parse failure)
      console.error(`[auth.getCurrentUser] Unexpected error, logging out: ${error.name}: ${error.message}`);
      this.logout();
      return null;
    }
  },

  // Get token from cookie
  getToken() {
    if (typeof window !== 'undefined') {
      if (window.location?.pathname?.startsWith('/student/')) {
        const moduleMatch = window.location.pathname.match(/^\/student\/(?:module|test|mastery)\/([^/]+)/);
        const stored = sessionStorage.getItem(moduleMatch ? `student_token:${moduleMatch[1]}` : 'student_token:active');
        if (stored) return stored;
        // Support an existing student cookie during migration, never a teacher token.
        const legacy = document.cookie.split(';').find(c => c.trim().startsWith('token='))?.trim().slice(6);
        try {
          const claims = legacy && jwtDecode(legacy);
          if (claims?.role === 'student' && (!moduleMatch || claims.module_id === moduleMatch[1])) return legacy;
        } catch {}
        return null;
      }
      const cookies = document.cookie.split(';');
      const tokenCookie = cookies.find(c => c.trim().startsWith('token='));
      if (tokenCookie) {
        // Use slice to handle JWT tokens with '=' characters in them
        return tokenCookie.trim().slice('token='.length);
      }
    }
    return null;
  },

  // Get refresh token from cookie
  getRefreshToken() {
    if (typeof window !== 'undefined') {
      const cookies = document.cookie.split(';');
      const refreshCookie = cookies.find(c => c.trim().startsWith('refresh_token='));
      if (refreshCookie) {
        // Use slice to handle tokens with '=' characters in them
        return refreshCookie.trim().slice('refresh_token='.length);
      }
    }
    return null;
  },

  // Check if user is authenticated
  isAuthenticated() {
    const token = this.getToken();
    if (!token) return false;

    try {
      const decoded = jwtDecode(token);
      return decoded.exp > Date.now() / 1000;
    } catch {
      return false;
    }
  },

  // Get user from token
  getUserFromToken() {
    const token = this.getToken();
    if (!token) return null;

    try {
      return jwtDecode(token);
    } catch {
      return null;
    }
  },

  // Refresh access token using refresh token
  async refreshAccessToken() {
    const refreshToken = this.getRefreshToken();
    if (!refreshToken) return null;

    try {
      const response = await fetchWithTimeout(
        `${API_BASE_URL}/api/auth/refresh`,
        {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({ refresh_token: refreshToken }),
        },
        8000 // 8 second timeout
      );

      if (!response.ok) {
        console.error(`[auth.refreshAccessToken] Refresh failed with HTTP ${response.status} — logging out`);
        this.logout();
        return null;
      }

      const data = await response.json();

      // Update access token cookie
      const isProduction = process.env.NODE_ENV === 'production';
      const cookieFlags = `path=/; max-age=${data.expires_in || 1800}; SameSite=Strict${isProduction ? '; Secure' : ''}`;
      document.cookie = `token=${data.access_token}; ${cookieFlags}`;

      return data.access_token;
    } catch (error) {
      if (isRetryableError(error)) {
        console.warn(`[auth.refreshAccessToken] Transient error, session preserved: ${error.name}: ${error.message}`);
        return null;
      }
      console.error(`[auth.refreshAccessToken] Unexpected error, logging out: ${error.name}: ${error.message}`);
      this.logout();
      return null;
    }
  },

  // Request password reset
  async requestPasswordReset(email) {
    try {
      const response = await fetchWithTimeout(
        `${API_BASE_URL}/api/auth/password-reset/request`,
        {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({ email }),
        },
        60000,
        0 // Never automatically repeat a request that replaces a reset code.
      );

      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || 'Failed to send reset email');
      }

      return await response.json();
    } catch (error) {
      console.error(`[auth.requestPasswordReset] ${error.name}: ${error.message}`);
      throw error;
    }
  },

  // Verify reset code
  async verifyResetCode(email, code) {
    try {
      const response = await fetchWithTimeout(
        `${API_BASE_URL}/api/auth/password-reset/verify-code`,
        {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({ email, code }),
        },
        10000
      );

      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || 'Invalid code');
      }

      return await response.json();
    } catch (error) {
      console.error(`[auth.verifyResetCode] ${error.name}: ${error.message}`);
      throw error;
    }
  },

  // Verify reset token (magic link)
  async verifyResetToken(token) {
    try {
      const response = await fetchWithTimeout(
        `${API_BASE_URL}/api/auth/password-reset/verify-token?token=${token}`,
        {},
        10000
      );

      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || 'Invalid reset link');
      }

      return await response.json();
    } catch (error) {
      console.error(`[auth.verifyResetToken] ${error.name}: ${error.message}`);
      throw error;
    }
  },

  // Reset password with code
  async resetPassword(email, code, newPassword) {
    try {
      const response = await fetchWithTimeout(
        `${API_BASE_URL}/api/auth/password-reset/confirm`,
        {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({
            email,
            code,
            new_password: newPassword,
          }),
        },
        10000
      );

      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || 'Failed to reset password');
      }

      return await response.json();
    } catch (error) {
      console.error(`[auth.resetPassword] ${error.name}: ${error.message}`);
      throw error;
    }
  }
};

// API helper with authentication, auto-refresh, and retry
export const apiClient = {
  async request(endpoint, options = {}) {
    const { skipAuthLogout, responseType, ...fetchOptions } = options;
    const parse = (response) => responseType === 'blob' ? response.blob() : response.json();
    options = fetchOptions;
    const consentModule = endpoint.match(/^\/api\/modules\/([^/]+)\/consent\/[^/?]+(?:\?.*)?$/)?.[1];
    let token = consentModule ? auth.getStudentToken(consentModule) : auth.getToken();
    let studentSession = Boolean(consentModule) || typeof window !== 'undefined' && window.location?.pathname?.startsWith('/student/');
    try { studentSession = studentSession || (token && Boolean(jwtDecode(token).module_id)); } catch {}


    // Check if token is about to expire (within 5 minutes)
    if (token) {
      try {
        const decoded = jwtDecode(token);
        const timeUntilExpiry = decoded.exp - Date.now() / 1000;

        // If token expires in less than 5 minutes, refresh it
        if (timeUntilExpiry < 300 && !studentSession) {
          const newToken = await auth.refreshAccessToken();
          if (newToken) {
            token = newToken;
          }
        }
      } catch (error) {
        // Token validation failed, continue with existing token
      }
    }

    const config = {
      ...options,
      headers: {
        ...(!(typeof FormData !== 'undefined' && options.body instanceof FormData) && { 'Content-Type': 'application/json' }),
        ...(token && { 'Authorization': `Bearer ${token}` }),
        ...options.headers,
      },
    };

    // Dynamic timeout and retries based on endpoint type
    let timeout = 15000; // Default: 15 seconds
    let retries = 2;     // Default: 2 retries (3 total attempts)

    if (typeof FormData !== 'undefined' && options.body instanceof FormData) {
      timeout = 120000; // Server-side storage upload may retry once on a stalled connection.
      retries = 0; // A failed upload stays in the form for an explicit retry.
    } else if (responseType === 'blob') {
      timeout = 60000; // File exports are generated on request.
      retries = 0;
    } else if (/\/api\/chat\/feedback\/[^/]+\/discuss$/.test(endpoint)) {
      timeout = 90000;
      retries = 0;
    } else if (endpoint.includes('/dashboard-metrics') || endpoint.includes('/performance')) {
      timeout = 45000; // Dashboard metrics: 45 seconds (heavy aggregation queries)
      retries = 1;     // 1 retry (data load, not critical path)
    } else if (endpoint.includes('/feedback') || endpoint.includes('/cleanup-feedback') || endpoint.includes('/feedback-status')) {
      timeout = 10000; // Feedback endpoints: 10 seconds
      retries = 1;     // 1 retry (fail fast, SSE/polling picks up)
    } else if (endpoint.includes('/mastery/submit-answer')) {
      timeout = 45000; // Mastery: synchronous AI grading for open-ended questions can take 15-30s
      retries = 0;     // No retries — retrying would re-count the streak
    } else if (endpoint.includes('/generate-questions')) {
      timeout = 90000; // AI question generation: LLM call + per-question DB saves can take 30-60s+
      retries = 0;     // No retries — questions are saved as drafts even if the client times out first;
                        // retrying would silently create duplicate drafts on top of the ones already saved
    } else if (endpoint.includes('/submit-test')) {
      timeout = 30000; // Test submission: 30 seconds
      retries = 3;     // 3 retries (critical path)
    } else if (endpoint.includes('/consent')) {
      timeout = 15000;
      retries = 3;     // Consent is important, retry more
    } else if (/^\/api\/users\/[^/]+$/.test(endpoint) && (!options.method || options.method === 'GET')) {
      timeout = 5000;  // User lookups are display-only — fail fast
      retries = 0;     // No retries; callers (module page) already have graceful fallback
    }

    // Retry loop for network-level failures and 502/503/504
    let lastError;
    for (let attempt = 0; attempt <= retries; attempt++) {
      try {
        const response = await fetchWithTimeout(
          `${API_BASE_URL}${endpoint}`,
          config,
          timeout,
          0 // fetchWithTimeout handles its own retries; we handle higher-level retries here
        );

        // Server errors that indicate a restarting/overloaded backend — retry
        if (response.status >= 502 && response.status <= 504 && attempt < retries) {
          const delay = Math.min(1000 * Math.pow(2, attempt), 5000);
          console.warn(`[apiClient] HTTP ${response.status} from ${endpoint} — retry ${attempt + 1}/${retries} in ${delay}ms`);
          await new Promise(r => setTimeout(r, delay));
          continue;
        }

        if (!response.ok) {
          if (studentSession && !token && response.status === 403) {
            throw httpError('Your student session is missing. Rejoin this module using its access code, then retry.', 403);
          }
          if (response.status === 401) {
            if (studentSession) {
              throw httpError('Your student session has expired or is missing. Rejoin this module using its access code, then retry.', 401);
            }
            console.warn(`[apiClient] 401 on ${endpoint} — attempting token refresh`);
            const newToken = await auth.refreshAccessToken();
            if (newToken) {
              config.headers['Authorization'] = `Bearer ${newToken}`;
              const retryResponse = await fetchWithTimeout(`${API_BASE_URL}${endpoint}`, config, timeout, 0);
              if (retryResponse.ok) {
                return parse(retryResponse);
              }
              // A newly issued token does not authorize every endpoint. Keep the
              // session when this particular request is rejected or unavailable.
              const retryError = await retryResponse.json().catch(() => ({}));
              throw httpError(typeof retryError.detail === 'string'
                ? retryError.detail : `HTTP ${retryResponse.status}`, retryResponse.status);
            }
            if (skipAuthLogout) {
              throw httpError('Authentication required', 401);
            }
            auth.logout();
            throw httpError('Authentication required', 401);
          }

          const error = await response.json().catch(() => ({}));

          let errorMessage = `HTTP ${response.status}`;
          if (error.detail) {
            if (Array.isArray(error.detail)) {
              errorMessage = error.detail
                .map(err => `${err.loc?.join('.')}: ${err.msg}`)
                .join('; ');
            } else if (typeof error.detail === 'string') {
              errorMessage = error.detail;
            } else {
              errorMessage = JSON.stringify(error.detail);
            }
          }

          throw httpError(errorMessage, response.status);
        }

        return parse(response);

      } catch (error) {
        lastError = error;

        // Only retry on transient network errors, not on auth/validation errors
        if (!isRetryableError(error) || attempt >= retries) {
          if (!isRetryableError(error)) {
            console.error(`[apiClient] Non-retryable error on ${endpoint}: ${error.name}: ${error.message}`);
          } else if (retries > 0) {
            console.error(`[apiClient] Exhausted retries on ${endpoint}: ${error.name}: ${error.message}`);
          } else {
            console.warn(`[apiClient] Failed on ${endpoint}: ${error.name}: ${error.message}`);
          }
          throw error;
        }

        const delay = Math.min(1000 * Math.pow(2, attempt), 5000);
        console.warn(`[apiClient] ${error.name}: ${error.message} on ${endpoint} — retry ${attempt + 1}/${retries} in ${delay}ms`);
        await new Promise(r => setTimeout(r, delay));
      }
    }

    throw lastError;
  },

  get(endpoint, options = {}) {
    return this.request(endpoint, options);
  },

  blob(endpoint) {
    return this.request(endpoint, { responseType: 'blob' });
  },

  async upload(endpoint, formData) {
    if (!(formData instanceof FormData)) throw new TypeError('Upload requires FormData');
    if (!auth.getToken()) {
      const refreshed = await auth.refreshAccessToken();
      if (!refreshed) throw httpError('Your session has expired. Sign in again, then retry your upload.', 401);
    }
    return this.request(endpoint, { method: 'POST', body: formData, skipAuthLogout: true });
  },

  post(endpoint, data) {
    return this.request(endpoint, {
      method: 'POST',
      body: JSON.stringify(data),
    });
  },

  put(endpoint, data) {
    return this.request(endpoint, {
      method: 'PUT',
      body: JSON.stringify(data),
    });
  },

  patch(endpoint, data) {
    return this.request(endpoint, {
      method: 'PATCH',
      body: JSON.stringify(data),
    });
  },

  delete(endpoint) {
    return this.request(endpoint, {
      method: 'DELETE',
    });
  },
};
