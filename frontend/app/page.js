"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  MessageCircle,
  Shield,
  ShieldAlert,
  Cpu,
  Wifi,
  WifiOff,
  Lock,
  LogOut,
  RefreshCw,
} from "lucide-react";
import ChatInterface from "@/components/ChatInterface";
import EngineLogs from "@/components/EngineLogs";
import CipherVisualizer from "@/components/CipherVisualizer";
import AuthScreen from "@/components/AuthScreen";
import { supabase, isUsingMock } from "@/utils/supabase";

const TABS = [
  { id: "chat", label: "Messages", icon: MessageCircle },
  { id: "logs", label: "Engine", icon: Shield },
  { id: "cipher", label: "Visualizer", icon: Cpu },
];

const pageVariants = {
  enter: (direction) => ({
    x: direction > 0 ? 60 : -60,
    opacity: 0,
    scale: 0.98,
  }),
  center: {
    x: 0,
    opacity: 1,
    scale: 1,
  },
  exit: (direction) => ({
    x: direction < 0 ? 60 : -60,
    opacity: 0,
    scale: 0.98,
  }),
};

export default function Home() {
  const [activeTab, setActiveTab] = useState("chat");
  const [direction, setDirection] = useState(0);
  const [messages, setMessages] = useState([]);
  const [logs, setLogs] = useState([]);
  const [wsStatus, setWsStatus] = useState("disconnected");
  const [identity, setIdentity] = useState(null);
  const [onlineUsers, setOnlineUsers] = useState([]);
  const [selectedPeer, setSelectedPeer] = useState(null);
  const [authError, setAuthError] = useState(null);
  const [reconnectPaused, setReconnectPaused] = useState(false);

  // Track handshake state per peer: { [peerId]: { simulated: boolean, quantumResistant: boolean } }
  const [peerSessions, setPeerSessions] = useState({});

  const wsRef = useRef(null);
  const reconnectRef = useRef(null);
  const connectRef = useRef(null);
  const tokenFailuresRef = useRef(0);
  const stopReconnectRef = useRef(false);

  const addLog = useCallback((entry) => {
    setLogs((prev) => [
      ...prev,
      { ...entry, id: Date.now() + Math.random(), receivedAt: Date.now() },
    ]);
  }, []);

  const connectWebSocket = useCallback((user) => {
    if (!user) return;
    if (
      wsRef.current?.readyState === WebSocket.OPEN ||
      wsRef.current?.readyState === WebSocket.CONNECTING
    ) {
      return;
    }

    clearTimeout(reconnectRef.current);

    const wsUrl = process.env.NEXT_PUBLIC_WS_URL || "ws://localhost:8765";
    const ws = new WebSocket(wsUrl);
    wsRef.current = ws;

    ws.onopen = () => {
      if (wsRef.current !== ws) return;
      setWsStatus("connected");
      addLog({
        event: "ws_connect",
        detail: `WebSocket connected. Authenticating as ${user.name}...`,
      });
      // Immediately authenticate session on server (omit token in mock mode; never log token)
      const authMessage = {
        type: "auth",
        id: user.id,
        name: user.name,
        email: user.email,
      };
      if (!isUsingMock && user.token) {
        authMessage.token = user.token;
      }
      ws.send(JSON.stringify(authMessage));
    };

    ws.onclose = () => {
      if (wsRef.current !== ws) return;
      wsRef.current = null;
      setWsStatus("disconnected");
      setPeerSessions({});
      addLog({
        event: "ws_disconnect",
        detail: "WebSocket connection closed",
      });
      // Auto-reconnect after 3s unless stopped after repeated token failures
      if (!stopReconnectRef.current) {
        reconnectRef.current = setTimeout(() => {
          connectRef.current?.(user);
        }, 3000);
      }
    };

    ws.onerror = () => {
      if (wsRef.current !== ws) return;
      setWsStatus("error");
    };

    ws.onmessage = (event) => {
      if (wsRef.current !== ws) return;
      try {
        const data = JSON.parse(event.data);

        switch (data.type) {
          case "identity":
            tokenFailuresRef.current = 0;
            stopReconnectRef.current = false;
            setReconnectPaused(false);
            setAuthError(null);
            addLog({
              event: "identity",
              detail: `Identity confirmed by server: ${data.name} (${data.email})`,
            });
            break;

          case "users_list": {
            // Filter out current user and prune sessions/selection for peers no longer online
            const others = data.users.filter((u) => u.id !== user.id);
            const onlineIds = new Set(others.map((u) => u.id));
            setOnlineUsers(others);
            setPeerSessions((prev) => {
              let changed = false;
              const next = {};
              for (const [peerId, session] of Object.entries(prev)) {
                if (onlineIds.has(peerId)) {
                  next[peerId] = session;
                } else {
                  changed = true;
                }
              }
              return changed ? next : prev;
            });
            setSelectedPeer((prev) => (prev && !onlineIds.has(prev.id) ? null : prev));
            break;
          }

          case "system": {
            const text = typeof data.text === "string" ? data.text : "";
            const lower = text.toLowerCase();
            addLog({ event: "system", detail: text });

            if (lower.includes("invalid or missing token")) {
              tokenFailuresRef.current += 1;
              setAuthError(text);
              if (tokenFailuresRef.current > 5) {
                stopReconnectRef.current = true;
                setReconnectPaused(true);
                addLog({
                  event: "system",
                  detail: "Stopped auto-reconnecting after 5 consecutive token authentication failures.",
                });
              }
              if (
                ws.readyState === WebSocket.OPEN ||
                ws.readyState === WebSocket.CONNECTING
              ) {
                ws.close();
              }
            } else if (lower.includes("already connected")) {
              setAuthError(text);
              if (
                ws.readyState === WebSocket.OPEN ||
                ws.readyState === WebSocket.CONNECTING
              ) {
                ws.close();
              }
            }
            break;
          }

          case "engine_log":
            addLog(data);
            break;

          case "handshake_complete":
            setPeerSessions((prev) => ({
              ...prev,
              [data.peer_id]: {
                simulated: Boolean(data.simulated),
                quantumResistant: Boolean(data.quantum_resistant),
              },
            }));
            addLog({
              event: "handshake_complete",
              simulated: Boolean(data.simulated),
              detail: data.simulated
                ? `Simulated channel (demo) established with ${data.peer_name} using ${data.algorithm}`
                : `Secure channel (demo) established with ${data.peer_name} using ${data.algorithm}`,
            });
            break;

          case "network":
            addLog({
              event: "network_transit",
              detail: `Ciphertext in transit (${data.text.length / 2} bytes)`,
              hex: data.text,
              sender: data.sender,
            });
            break;

          case "chat":
            setMessages((prev) => [
              ...prev,
              {
                id: Date.now() + Math.random(),
                text: data.text,
                sender: data.sender,
                senderId: data.sender_id,
                targetId: data.target_id,
                isSelf: data.is_self,
                timestamp: data.timestamp,
              },
            ]);
            break;

          default:
            addLog({
              event: "unknown",
              detail: `Unknown message: ${data.type}`,
            });
        }
      } catch (err) {
        console.error("Failed to parse WS message:", err);
      }
    };
  }, [addLog]);

  useEffect(() => {
    connectRef.current = connectWebSocket;
  }, [connectWebSocket]);

  useEffect(() => {
    let active = true;

    // Check initial session if using real Supabase
    if (!isUsingMock && supabase) {
      supabase.auth.getSession().then(({ data: { session } }) => {
        if (!active) return;
        if (session?.user) {
          const user = {
            id: session.user.id,
            email: session.user.email,
            name: session.user.user_metadata?.full_name || session.user.email.split("@")[0],
            token: session.access_token,
          };
          tokenFailuresRef.current = 0;
          stopReconnectRef.current = false;
          setReconnectPaused(false);
          setAuthError(null);
          setIdentity(user);
          connectWebSocket(user);
        }
      });
    }

    return () => {
      active = false;
      clearTimeout(reconnectRef.current);
      const prevWs = wsRef.current;
      wsRef.current = null;
      prevWs?.close();
    };
  }, [connectWebSocket]);

  const handleAuthSuccess = (user) => {
    tokenFailuresRef.current = 0;
    stopReconnectRef.current = false;
    setReconnectPaused(false);
    setAuthError(null);
    setIdentity(user);
    connectWebSocket(user);
  };

  const handleManualRetry = async () => {
    if (!identity) return;
    let nextUser = identity;
    if (!isUsingMock && supabase) {
      const {
        data: { session },
      } = await supabase.auth.getSession();
      if (session?.user) {
        nextUser = {
          id: session.user.id,
          email: session.user.email,
          name: session.user.user_metadata?.full_name || session.user.email.split("@")[0],
          token: session.access_token,
        };
        setIdentity(nextUser);
      }
    }
    tokenFailuresRef.current = 0;
    stopReconnectRef.current = false;
    setReconnectPaused(false);
    setAuthError(null);
    connectWebSocket(nextUser);
  };

  const handleSignOut = async () => {
    if (!isUsingMock && supabase) {
      await supabase.auth.signOut();
    }
    clearTimeout(reconnectRef.current);
    const prevWs = wsRef.current;
    wsRef.current = null;
    prevWs?.close();
    tokenFailuresRef.current = 0;
    stopReconnectRef.current = false;
    setReconnectPaused(false);
    setAuthError(null);
    setIdentity(null);
    setWsStatus("disconnected");
    setOnlineUsers([]);
    setSelectedPeer(null);
    setPeerSessions({});
    setMessages([]);
  };

  const initiateSession = (peerId) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(
        JSON.stringify({
          type: "initiate_session",
          target_id: peerId,
        })
      );
    }
  };

  const sendMessage = useCallback(
    (text) => {
      if (
        wsRef.current?.readyState === WebSocket.OPEN &&
        text.trim() &&
        selectedPeer
      ) {
        wsRef.current.send(
          JSON.stringify({
            type: "chat",
            text: text.trim(),
            target_id: selectedPeer.id,
          })
        );
      }
    },
    [selectedPeer]
  );

  const handleTabChange = (newTab) => {
    const oldIdx = TABS.findIndex((t) => t.id === activeTab);
    const newIdx = TABS.findIndex((t) => t.id === newTab);
    setDirection(newIdx > oldIdx ? 1 : -1);
    setActiveTab(newTab);
  };

  const activePeerSession = selectedPeer ? peerSessions[selectedPeer.id] || null : null;
  const isHandshakeComplete = Boolean(activePeerSession);
  const isSimulatedSession = Boolean(activePeerSession?.simulated);

  return (
    <div className="h-screen w-screen flex items-center justify-center p-4"
      style={{ background: "linear-gradient(145deg, #08080f 0%, #0d0d1a 40%, #0a0a15 100%)" }}>
      {/* Ambient glow */}
      <div className="fixed top-0 left-1/2 -translate-x-1/2 w-[600px] h-[300px] rounded-full opacity-20 blur-[100px] pointer-events-none"
        style={{ background: "radial-gradient(ellipse, rgba(139,92,246,0.3), transparent 70%)" }} />

      {/* Main container */}
      <div className="relative w-full max-w-[480px] h-[92vh] max-h-[860px] flex flex-col rounded-3xl overflow-hidden border border-white/[0.06]"
        style={{
          background: "linear-gradient(180deg, rgba(18,18,30,0.95) 0%, rgba(10,10,18,0.98) 100%)",
          boxShadow: "0 25px 80px rgba(0,0,0,0.6), 0 0 60px rgba(139,92,246,0.08)",
        }}>

        {/* ═══ Header ═══ */}
        <header className="flex-shrink-0 px-5 pt-5 pb-3">
          <div className="flex items-center justify-between mb-1">
            <div className="flex items-center gap-2.5">
              <div className="w-9 h-9 rounded-xl flex items-center justify-center"
                style={{ background: "linear-gradient(135deg, #8b5cf6, #6366f1)" }}>
                <Lock size={16} className="text-white" />
              </div>
              <div>
                <h1 className="text-base font-bold tracking-tight" style={{ color: "var(--text-primary)" }}>
                  CryptoChat <span className="gradient-text">PQ-SC</span>
                </h1>
                <p className="text-[10px] font-medium tracking-widest uppercase"
                  style={{ color: "var(--text-muted)" }}>
                  Post-Quantum Cryptography Demo
                </p>
              </div>
            </div>

            {/* Connection status (only visible when logged in) */}
            {identity && (
              <div className="flex items-center gap-1.5 px-2.5 py-1 rounded-full"
                style={{
                  background:
                    wsStatus === "connected"
                      ? isHandshakeComplete && isSimulatedSession
                        ? "rgba(245,158,11,0.12)"
                        : "var(--green-glow)"
                      : "rgba(239,68,68,0.1)",
                }}>
                {wsStatus === "connected" ? (
                  <Wifi
                    size={12}
                    style={{
                      color:
                        isHandshakeComplete && isSimulatedSession
                          ? "var(--amber)"
                          : "var(--green)",
                    }}
                  />
                ) : (
                  <WifiOff size={12} style={{ color: "var(--red)" }} />
                )}
                <span className="text-[10px] font-semibold uppercase tracking-wider"
                  style={{
                    color:
                      wsStatus === "connected"
                        ? isHandshakeComplete && isSimulatedSession
                          ? "var(--amber)"
                          : "var(--green)"
                        : "var(--red)",
                  }}>
                  {wsStatus === "connected"
                    ? isHandshakeComplete
                      ? isSimulatedSession
                        ? "Simulated"
                        : "Secured"
                      : "Online"
                    : "Offline"}
                </span>
                {wsStatus === "connected" && (
                  <span className="w-1.5 h-1.5 rounded-full pulse-glow"
                    style={{
                      background:
                        isHandshakeComplete && !isSimulatedSession
                          ? "var(--green)"
                          : "var(--amber)",
                    }} />
                )}
              </div>
            )}
          </div>

          {/* Identity and Logout pill */}
          {identity && (
            <div className="flex justify-between items-center mt-1">
              <motion.div
                initial={{ opacity: 0, y: -5 }}
                animate={{ opacity: 1, y: 0 }}
                className="text-[11px] font-medium px-3 py-1 rounded-full inline-flex items-center gap-1.5"
                style={{ background: "var(--accent-glow)", color: "var(--accent-light)" }}>
                <span className="w-1.5 h-1.5 rounded-full" style={{ background: "var(--accent)" }} />
                {identity.name}
              </motion.div>
              <button
                onClick={handleSignOut}
                className="text-[10px] flex items-center gap-1 text-[var(--text-muted)] hover:text-red-400 transition-colors"
              >
                <LogOut size={12} />
                Sign Out
              </button>
            </div>
          )}
        </header>

        {/* ═══ Auth Failure Banner ═══ */}
        <AnimatePresence>
          {identity && authError && (
            <motion.div
              initial={{ opacity: 0, y: -8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -8 }}
              transition={{ type: "spring", stiffness: 350, damping: 30 }}
              role="alert"
              className={`flex-shrink-0 mx-4 mb-2 px-3 py-2.5 rounded-xl flex items-start gap-2.5 border ${
                reconnectPaused
                  ? "bg-red-500/10 border-red-500/25 text-red-300"
                  : "bg-amber-500/10 border-amber-500/25 text-amber-300"
              }`}
            >
              <ShieldAlert
                size={15}
                className={`mt-0.5 flex-shrink-0 ${
                  reconnectPaused ? "text-red-400" : "text-amber-400"
                }`}
              />
              <div className="flex-1 min-w-0 text-[11px] leading-snug">
                <p className="font-medium break-words">{authError}</p>
                <p className="text-[10px] opacity-80 mt-0.5">
                  {reconnectPaused
                    ? "Auto-reconnect stopped after 5 consecutive token failures. Retry or sign out and sign in again."
                    : "Retrying connection in 3s..."}
                </p>
              </div>
              {reconnectPaused && (
                <button
                  onClick={handleManualRetry}
                  className="flex-shrink-0 inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[10px] font-semibold bg-white/[0.06] hover:bg-white/[0.12] text-white transition-colors cursor-pointer"
                >
                  <RefreshCw size={11} />
                  Retry
                </button>
              )}
            </motion.div>
          )}
        </AnimatePresence>

        {/* ═══ Content Area ═══ */}
        <main className="flex-1 min-h-0 relative overflow-hidden">
          {!identity ? (
            <AuthScreen onAuthSuccess={handleAuthSuccess} />
          ) : (
            <AnimatePresence mode="wait" custom={direction}>
              <motion.div
                key={activeTab}
                custom={direction}
                variants={pageVariants}
                initial="enter"
                animate="center"
                exit="exit"
                transition={{ type: "spring", stiffness: 350, damping: 35, mass: 0.8 }}
                className="absolute inset-0"
              >
                {activeTab === "chat" && (
                  <ChatInterface
                    messages={messages}
                    onSend={sendMessage}
                    identity={identity}
                    onlineUsers={onlineUsers}
                    selectedPeer={selectedPeer}
                    setSelectedPeer={setSelectedPeer}
                    initiateSession={initiateSession}
                    isConnected={wsStatus === "connected"}
                    handshakeComplete={isHandshakeComplete}
                    isSimulated={isSimulatedSession}
                  />
                )}
                {activeTab === "logs" && <EngineLogs logs={logs} />}
                {activeTab === "cipher" && <CipherVisualizer />}
              </motion.div>
            </AnimatePresence>
          )}
        </main>

        {/* ═══ Bottom Navigation (only visible when logged in) ═══ */}
        {identity && (
          <nav className="flex-shrink-0 px-4 pb-4 pt-2">
            <div className="flex items-center justify-around rounded-2xl p-1.5"
              style={{ background: "rgba(18,18,30,0.8)", border: "1px solid var(--border)" }}>
              {TABS.map((tab) => {
                const isActive = activeTab === tab.id;
                const Icon = tab.icon;
                return (
                  <button
                    key={tab.id}
                    id={`nav-${tab.id}`}
                    onClick={() => handleTabChange(tab.id)}
                    className="relative flex flex-col items-center gap-0.5 px-5 py-2 rounded-xl transition-all duration-200"
                    style={
                      isActive
                        ? { background: "var(--accent-glow)", color: "var(--accent-light)" }
                        : { color: "var(--text-muted)" }
                    }
                  >
                    {isActive && (
                      <motion.div
                        layoutId="navIndicator"
                        className="absolute inset-0 rounded-xl"
                        style={{
                          background: "var(--accent-glow)",
                          border: "1px solid var(--border-accent)",
                        }}
                        transition={{ type: "spring", stiffness: 400, damping: 30 }}
                      />
                    )}
                    <Icon size={18} className="relative z-10" />
                    <span className="text-[10px] font-semibold relative z-10 tracking-wide">
                      {tab.label}
                    </span>
                  </button>
                );
              })}
            </div>
          </nav>
        )}
      </div>
    </div>
  );
}
