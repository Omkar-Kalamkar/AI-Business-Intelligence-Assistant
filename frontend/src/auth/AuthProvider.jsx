import {
  useCallback,
  useEffect,
  useMemo,
  useState
} from "react";

import {
  changePassword as changePasswordApi,
  clearToken,
  fetchCurrentUser,
  getApiError,
  getToken,
  login as loginApi,
  logout as logoutApi,
  register as registerApi,
  setToken,
  UNAUTHORIZED_EVENT,
  updateProfile as updateProfileApi
} from "../api";
import { AuthContext, canWrite } from "./authContext";

const TOKEN_EXPIRY_KEY = "insightai_token_expires_at";

const readTokenExpiry = () => {
  try {
    const value = Number(window.localStorage.getItem(TOKEN_EXPIRY_KEY));
    return Number.isFinite(value) && value > 0 ? value : null;
  } catch {
    return null;
  }
};

const storeTokenExpiry = (expiresIn) => {
  try {
    const seconds = Number(expiresIn);
    if (Number.isFinite(seconds) && seconds > 0) {
      window.localStorage.setItem(
        TOKEN_EXPIRY_KEY,
        String(Date.now() + seconds * 1000)
      );
    } else {
      window.localStorage.removeItem(TOKEN_EXPIRY_KEY);
    }
  } catch {
    return;
  }
};

const clearStoredTokenExpiry = () => {
  try {
    window.localStorage.removeItem(TOKEN_EXPIRY_KEY);
  } catch {
    return;
  }
};

export default function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [token, setAuthToken] = useState(() => {
    const stored = getToken();
    const expiresAt = readTokenExpiry();
    if (stored && expiresAt && Date.now() >= expiresAt) {
      clearToken();
      clearStoredTokenExpiry();
      return null;
    }
    return stored;
  });
  const [loading, setLoading] = useState(() => Boolean(token));
  const [error, setError] = useState("");

  useEffect(() => {
    const handleUnauthorized = () => {
      clearStoredTokenExpiry();
      setUser(null);
      setAuthToken(null);
      setError("");
    };

    window.addEventListener(UNAUTHORIZED_EVENT, handleUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, handleUnauthorized);
  }, []);

  useEffect(() => {
    if (!token) return;

    let active = true;
    fetchCurrentUser()
      .then((response) => {
        if (active) setUser(response.data);
      })
      .catch(() => {
        if (active) {
          clearToken();
          setAuthToken(null);
          setUser(null);
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [token]);

  useEffect(() => {
    if (!token) return;

    const expiresAt = readTokenExpiry();
    if (!expiresAt) return;

    const timer = window.setTimeout(() => {
      clearToken();
      clearStoredTokenExpiry();
      setAuthToken(null);
      setUser(null);
      setError("");
      setLoading(false);
    }, Math.max(expiresAt - Date.now(), 0));

    return () => window.clearTimeout(timer);
  }, [token]);

  const login = useCallback(async (email, password) => {
    setError("");
    try {
      const response = await loginApi(email, password);
      setToken(response.data.access_token);
      storeTokenExpiry(response.data.expires_in);
      setAuthToken(response.data.access_token);
      setUser(response.data.user);
      setLoading(false);
      return response.data;
    } catch (err) {
      const message = getApiError(err, "Unable to sign in.");
      setError(message);
      throw err;
    }
  }, []);

  const registerAccount = useCallback(async (payload) => {
    setError("");
    try {
      const response = await registerApi(payload);
      return response.data;
    } catch (err) {
      const message = getApiError(err, "Unable to create the account.");
      setError(message);
      throw err;
    }
  }, []);

  const logout = useCallback(async () => {
    try {
      if (getToken()) await logoutApi();
    } catch {
      return;
    } finally {
      clearToken();
      clearStoredTokenExpiry();
      setAuthToken(null);
      setUser(null);
      setError("");
      setLoading(false);
    }
  }, []);

  const updateProfile = useCallback(async (payload) => {
    setError("");
    try {
      const response = await updateProfileApi(payload);
      if (payload.new_password) {
        clearToken();
        clearStoredTokenExpiry();
        setAuthToken(null);
        setUser(null);
      } else {
        setUser(response.data.user);
      }
      return response.data;
    } catch (err) {
      const message = getApiError(err, "Unable to update the profile.");
      setError(message);
      throw err;
    }
  }, []);

  const changePassword = useCallback(async (payload) => {
    setError("");
    try {
      const response = await changePasswordApi(payload);
      clearToken();
      clearStoredTokenExpiry();
      setAuthToken(null);
      setUser(null);
      return response.data;
    } catch (err) {
      const message = getApiError(err, "Unable to change the password.");
      setError(message);
      throw err;
    }
  }, []);

  const value = useMemo(
    () => ({
      user,
      token,
      loading,
      error,
      login,
      registerAccount,
      logout,
      updateProfile,
      changePassword,
      canWrite: canWrite(user)
    }),
    [
      user,
      token,
      loading,
      error,
      login,
      registerAccount,
      logout,
      updateProfile,
      changePassword
    ]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
