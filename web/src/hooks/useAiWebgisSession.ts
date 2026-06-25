
import { useCallback, useEffect, useRef, useState } from "react";

const STORAGE_KEY = "ai-webgis-session";

interface AiWebgisSession {
  sessionId: string;  // 就是 LangGraph thread ID
  createdAt: number;
}

export interface UseAiWebgisSessionResult {
  sessionId: string;
  isNew: boolean;
  clearSession: () => void;
}

/**
 * Hook for managing AI WebGIS conversation session.
 * Generates and persists session_id in localStorage for conversation history tracking.
 */
export function useAiWebgisSession(): UseAiWebgisSessionResult {
  const [sessionId, setSessionId] = useState<string>("");
  const [isNew, setIsNew] = useState(false);
  const initializedRef = useRef(false);

  // Load or create session on mount (client-side only)
  useEffect(() => {
    // Skip if already initialized (handles React Strict Mode double-call)
    if (initializedRef.current) return;
    initializedRef.current = true;

    try {
      const stored = localStorage.getItem(STORAGE_KEY);
      if (stored) {
        const session: AiWebgisSession = JSON.parse(stored);
        setSessionId(session.sessionId);
        setIsNew(false);
      } else {
        // Create new session
        const newId = generateThreadId();
        const session: AiWebgisSession = {
          sessionId: newId,
          createdAt: Date.now(),
        };
        localStorage.setItem(STORAGE_KEY, JSON.stringify(session));
        setSessionId(newId);
        setIsNew(true);
      }
    } catch {
      // localStorage unavailable, create in-memory session
      const newId = generateThreadId();
      setSessionId(newId);
      setIsNew(true);
    }
  }, []);

  const clearSession = useCallback(() => {
    const newId = generateThreadId();
    const session: AiWebgisSession = {
      sessionId: newId,
      createdAt: Date.now(),
    };
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(session));
    } catch {
      // Ignore storage errors
    }
    setSessionId(newId);
    setIsNew(true);
  }, []);

  return {
    sessionId,
    isNew,
    clearSession,
  };
}

function generateThreadId(): string {
  // Use UUID format to match backend thread IDs
  return crypto.randomUUID();
}