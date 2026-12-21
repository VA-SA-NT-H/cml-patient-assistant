import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Avatar, Badge, Box, CircularProgress, IconButton, List, ListItemButton,
  ListItemText, Paper, TextField, Typography, useMediaQuery, useTheme,
} from '@mui/material';
import SendIcon from '@mui/icons-material/Send';
import DoneIcon from '@mui/icons-material/Done';
import DoneAllIcon from '@mui/icons-material/DoneAll';
import ArrowBackIcon from '@mui/icons-material/ArrowBack';
import ForumIcon from '@mui/icons-material/Forum';
import { apiClient } from '../api';
import { useAuth } from '../context/AuthContext';

interface SupporterThread {
  grant_id: number;
  patient_id: string;
  caregiver_user_id: string;
  counterpart_user_id: string;
  counterpart_name: string | null;
  counterpart_picture_url: string | null;
  last_message: string | null;
  last_at: string | null;
  unread_count: number;
  my_role: 'patient' | 'supporter';
}

interface SupporterMessage {
  id?: number;
  temp_id?: string;
  sender_user_id: string;
  sender_role: 'patient' | 'supporter';
  content: string;
  created_at?: string | null;
  read_at?: string | null;
}

function fmtTime(iso?: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? ''
    : d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

export function Messages() {
  const { user, intent, activePatientId } = useAuth();
  const theme = useTheme();
  const isSmall = useMediaQuery(theme.breakpoints.down('sm'));

  const [threads, setThreads] = useState<SupporterThread[]>([]);
  const [loadingThreads, setLoadingThreads] = useState(true);
  const [selectedGrantId, setSelectedGrantId] = useState<number | null>(null);
  const [messages, setMessages] = useState<SupporterMessage[]>([]);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [input, setInput] = useState('');
  const [peerOnline, setPeerOnline] = useState(false);
  const [peerTyping, setPeerTyping] = useState(false);
  const [wsConnected, setWsConnected] = useState(false);

  const wsRef = useRef<WebSocket | null>(null);
  const messagesRef = useRef<SupporterMessage[]>(messages);
  messagesRef.current = messages;
  const selectedThread =
    threads.find(t => t.grant_id === selectedGrantId) ?? null;
  const selectedRef = useRef<SupporterThread | null>(null);
  selectedRef.current = selectedThread;
  const bottomRef = useRef<HTMLDivElement>(null);
  const typingTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastTypingSentRef = useRef(0);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, peerTyping]);

  const loadThreads = useCallback(async () => {
    try {
      const data = await apiClient.getSupporterThreads();
      setThreads(Array.isArray(data) ? data : []);
    } catch {
      setThreads([]);
    } finally {
      setLoadingThreads(false);
    }
  }, []);

  useEffect(() => { loadThreads(); }, [loadThreads]);

  // Supporters land on the thread for the patient they are currently viewing.
  useEffect(() => {
    if (selectedGrantId !== null || threads.length === 0) return;
    const match =
      intent === 'support' && activePatientId
        ? threads.find(t => t.patient_id === activePatientId)
        : undefined;
    setSelectedGrantId((match ?? threads[0]).grant_id);
  }, [threads, selectedGrantId, intent, activePatientId]);

  const markRead = useCallback(async (grantId: number) => {
    try {
      await apiClient.markSupporterRead(grantId);
      setThreads(prev =>
        prev.map(t => (t.grant_id === grantId ? { ...t, unread_count: 0 } : t)),
      );
    } catch { /* read marking is best-effort; next open retries */ }
  }, []);

  // Load history for the selected thread.
  useEffect(() => {
    if (selectedGrantId === null) return;
    let cancelled = false;
    (async () => {
      setLoadingHistory(true);
      setMessages([]);
      setPeerOnline(false);
      setPeerTyping(false);
      try {
        const history = await apiClient.getSupporterMessages(selectedGrantId);
        if (!cancelled && Array.isArray(history)) {
          setMessages(history);
          markRead(selectedGrantId);
        }
      } catch {
        if (!cancelled) setMessages([]);
      } finally {
        if (!cancelled) setLoadingHistory(false);
      }
    })();
    return () => { cancelled = true; };
  }, [selectedGrantId, markRead]);

  // Live WebSocket for the selected thread (reconnect + replay on drop).
  useEffect(() => {
    if (selectedGrantId === null || !selectedThread || !user) return;
    let cancelled = false;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

    const connect = async () => {
      if (cancelled) return;
      const thread = selectedThread;
      const url = await apiClient.getSupporterWsUrl(thread.patient_id, thread.grant_id);
      if (cancelled) return;
      const ws = new WebSocket(url);
      wsRef.current = ws;

      ws.onopen = () => { if (!cancelled) setWsConnected(true); };
      ws.onmessage = (event) => {
        let data: any;
        try { data = JSON.parse(event.data); } catch { return; }
        if (data.type === 'presence') {
          setPeerOnline(Boolean(data.online));
        } else if (data.type === 'typing') {
          setPeerTyping(Boolean(data.typing));
        } else if (data.type === 'message' && data.message) {
          setMessages(prev => {
            if (data.message.id && prev.some(m => m.id === data.message.id)) return prev;
            return [...prev, data.message];
          });
          markRead(thread.grant_id);
        } else if (data.type === 'ack' && data.message) {
          setMessages(prev =>
            prev.map(m => (m.temp_id && m.temp_id === data.temp_id ? data.message : m)),
          );
        } else if (data.type === 'read') {
          setMessages(prev =>
            prev.map(m =>
              m.sender_user_id === user.user_id && !m.read_at
                ? { ...m, read_at: data.at ?? new Date().toISOString() }
                : m,
            ),
          );
        } else if (data.type === 'error') {
          console.error('Supporter chat error:', data.message);
        }
      };
      ws.onclose = () => {
        if (cancelled) return;
        setWsConnected(false);
        wsRef.current = null;
        // Replay anything missed while disconnected, then reconnect.
        reconnectTimer = setTimeout(async () => {
          if (cancelled) return;
          const lastId = [...messagesRef.current].reverse().find(m => m.id)?.id;
          if (lastId) {
            try {
              const missed = await apiClient.getSupporterMessages(thread.grant_id, lastId);
              if (!cancelled && Array.isArray(missed) && missed.length) {
                setMessages(prev => {
                  const fresh = missed.filter(
                    (m: SupporterMessage) => !prev.some(p => p.id === m.id),
                  );
                  return [...prev, ...fresh];
                });
                markRead(thread.grant_id);
              }
            } catch { /* reconnect below still restores live delivery */ }
          }
          connect();
        }, 2000);
      };
      ws.onerror = () => { try { ws.close(); } catch { /* close triggers reconnect */ } };
    };

    connect();
    return () => {
      cancelled = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      try { wsRef.current?.close(); } catch { /* already closed */ }
      wsRef.current = null;
      setWsConnected(false);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedGrantId]);

  const emitTyping = (typing: boolean) => {
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    ws.send(JSON.stringify({ type: 'typing', typing }));
    lastTypingSentRef.current = Date.now();
  };

  const handleInputChange = (value: string) => {
    setInput(value);
    const now = Date.now();
    if (value.trim() && now - lastTypingSentRef.current > 2000) emitTyping(true);
    if (typingTimerRef.current) clearTimeout(typingTimerRef.current);
    typingTimerRef.current = setTimeout(() => emitTyping(false), 2500);
  };

  const handleSend = () => {
    const content = input.trim();
    const thread = selectedThread;
    const ws = wsRef.current;
    if (!content || !thread || !user) return;
    if (typingTimerRef.current) clearTimeout(typingTimerRef.current);
    emitTyping(false);
    const tempId = `tmp-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    setMessages(prev => [
      ...prev,
      {
        temp_id: tempId,
        sender_user_id: user.user_id,
        sender_role: thread.my_role,
        content,
        created_at: new Date().toISOString(),
        read_at: null,
      },
    ]);
    setInput('');
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'send', content, temp_id: tempId }));
    }
  };

  const threadList = (
    <Paper elevation={0} sx={{ width: { xs: '100%', sm: 300 }, flexShrink: 0, borderRadius: 2, overflow: 'hidden', display: 'flex', flexDirection: 'column' }}>
      <Box sx={{ px: 2, py: 1.5, borderBottom: '1px solid', borderColor: 'divider' }}>
        <Typography variant="h6" sx={{ fontFamily: '"Space Grotesk", sans-serif', fontWeight: 700, fontSize: '1rem' }}>
          Messages
        </Typography>
        <Typography variant="caption" color="text.secondary">
          Direct chat with {intent === 'support' ? 'your patient' : 'your supporter'}
        </Typography>
      </Box>
      {loadingThreads ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}><CircularProgress size={24} /></Box>
      ) : threads.length === 0 ? (
        <Box sx={{ px: 2, py: 4, textAlign: 'center' }}>
          <ForumIcon sx={{ fontSize: 36, color: 'text.secondary', opacity: 0.35, mb: 1 }} />
          <Typography variant="body2" color="text.secondary">
            {intent === 'support'
              ? 'No patient has granted you access yet. Accept an invitation from Sharing first.'
              : 'No supporters yet. Invite one from Sharing — then you can chat here.'}
          </Typography>
        </Box>
      ) : (
        <List sx={{ overflowY: 'auto' }}>
          {threads.map(t => (
            <ListItemButton
              key={t.grant_id}
              selected={t.grant_id === selectedGrantId}
              onClick={() => setSelectedGrantId(t.grant_id)}
            >
              <Avatar src={t.counterpart_picture_url ?? undefined} sx={{ width: 36, height: 36, mr: 1.5, fontSize: '0.85rem' }}>
                {(t.counterpart_name ?? '?').charAt(0).toUpperCase()}
              </Avatar>
              <ListItemText
                primary={t.counterpart_name ?? 'Unknown'}
                secondary={t.last_message ?? 'No messages yet'}
                slotProps={{
                  secondary: { noWrap: true, typography: { fontSize: '0.75rem' } },
                }}
              />
              {t.unread_count > 0 && (
                <Badge badgeContent={t.unread_count} color="error" sx={{ ml: 1 }} />
              )}
            </ListItemButton>
          ))}
        </List>
      )}
    </Paper>
  );

  const conversation = selectedThread ? (
    <Paper elevation={0} sx={{ flex: 1, minWidth: 0, borderRadius: 2, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, px: 2, py: 1.25, borderBottom: '1px solid', borderColor: 'divider' }}>
        {isSmall && (
          <IconButton size="small" onClick={() => setSelectedGrantId(null)} aria-label="Back to threads">
            <ArrowBackIcon fontSize="small" />
          </IconButton>
        )}
        <Avatar src={selectedThread.counterpart_picture_url ?? undefined} sx={{ width: 34, height: 34, fontSize: '0.8rem' }}>
          {(selectedThread.counterpart_name ?? '?').charAt(0).toUpperCase()}
        </Avatar>
        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Typography variant="body2" sx={{ fontWeight: 600 }} noWrap>
            {selectedThread.counterpart_name ?? 'Unknown'}
          </Typography>
          <Typography variant="caption" sx={{ color: peerOnline ? 'success.main' : 'text.secondary' }}>
            {peerTyping ? 'typing…' : peerOnline ? 'Online' : wsConnected ? 'Offline' : 'Connecting…'}
          </Typography>
        </Box>
      </Box>

      <Box sx={{ flex: 1, overflowY: 'auto', px: 2, py: 1.5 }}>
        {loadingHistory ? (
          <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}><CircularProgress size={24} /></Box>
        ) : messages.length === 0 ? (
          <Typography variant="body2" color="text.secondary" sx={{ textAlign: 'center', py: 4 }}>
            No messages yet — say hello.
          </Typography>
        ) : (
          messages.map((m, i) => {
            const mine = m.sender_user_id === user?.user_id;
            return (
              <Box key={m.id ?? m.temp_id ?? i} sx={{ display: 'flex', justifyContent: mine ? 'flex-end' : 'flex-start', mb: 1 }}>
                <Box
                  sx={{
                    maxWidth: '75%',
                    px: 1.5, py: 1,
                    borderRadius: mine ? '16px 16px 4px 16px' : '16px 16px 16px 4px',
                    bgcolor: mine ? 'primary.main' : 'action.hover',
                    color: mine ? 'white' : 'text.primary',
                  }}
                >
                  <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
                    {m.content}
                  </Typography>
                  <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'flex-end', gap: 0.5, mt: 0.25 }}>
                    <Typography variant="caption" sx={{ opacity: 0.75, fontSize: '0.6rem' }}>
                      {fmtTime(m.created_at)}
                    </Typography>
                    {mine && (
                      m.read_at
                        ? <DoneAllIcon sx={{ fontSize: 14 }} />
                        : <DoneIcon sx={{ fontSize: 14, opacity: 0.7 }} />
                    )}
                  </Box>
                </Box>
              </Box>
            );
          })
        )}
        {peerTyping && (
          <Typography variant="caption" color="text.secondary" sx={{ fontStyle: 'italic' }}>
            {selectedThread.counterpart_name ?? 'They'} is typing…
          </Typography>
        )}
        <div ref={bottomRef} />
      </Box>

      <Box sx={{ display: 'flex', alignItems: 'flex-end', gap: 1, p: 1.5, borderTop: '1px solid', borderColor: 'divider' }}>
        <TextField
          fullWidth
          multiline
          maxRows={4}
          size="small"
          placeholder="Write a message…"
          value={input}
          onChange={(e) => handleInputChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              handleSend();
            }
          }}
          aria-label="Message"
        />
        <IconButton
          color="primary"
          onClick={handleSend}
          disabled={!input.trim()}
          aria-label="Send message"
          sx={{ borderRadius: 2, bgcolor: input.trim() ? 'primary.main' : 'transparent', color: input.trim() ? 'white' : 'text.secondary' }}
        >
          <SendIcon fontSize="small" />
        </IconButton>
      </Box>
    </Paper>
  ) : (
    <Paper elevation={0} sx={{ flex: 1, minWidth: 0, borderRadius: 2, display: 'flex', alignItems: 'center', justifyContent: 'center', p: 3 }}>
      <Typography variant="body2" color="text.secondary">
        Select a conversation to start chatting.
      </Typography>
    </Paper>
  );

  return (
    <Box sx={{ flex: 1, display: 'flex', gap: 2, p: { xs: 1.5, sm: 3 }, minHeight: 0 }}>
      {isSmall ? (selectedThread ? conversation : threadList) : (<>{threadList}{conversation}</>)}
    </Box>
  );
}
