
"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import { useRouter } from "next/navigation";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Prism as SyntaxHighlighter } from "react-syntax-highlighter";
import { oneDark } from "react-syntax-highlighter/dist/esm/styles/prism";
import {
  apiFetch,
  AuthUser,
  getCurrentUser,
  logoutUser,
} from "@/lib/auth";

type Citation = {
  document_id?: string;
  filename: string;
  page_number?: number | null;
  chunk_id?: string;
  score?: number;
};

type Message = {
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
};

type UploadedDocument = {
  id: string;
  thread_id: string;
  filename: string;
  file_type: string;
  file_size: number;
  chunk_count: number;
  status: string;
  error_message?: string | null;
  created_at: string;
};

type PendingApproval = {
  id: string;
  thread_id: string;
  tool_name: string;
  tool_call_id: string;
  arguments: Record<string, unknown>;
  summary: string;
  status: "pending" | "approved" | "rejected";
  created_at: string;
};

type Conversation = [
  string,
  string,
  string,
  string,
  boolean?
];

// =====================================================
// REPAIR MALFORMED AI CODE FORMATTING
// =====================================================

function normalizeAssistantMarkdown(content: string): string {
  let normalized = content;

  normalized = normalized.replace(
    /\*\*([a-zA-Z0-9_+#-]+)\*\*\s*Copy code\s*`([\s\S]*?)`/gi,
    (_match, language: string, code: string) =>
      `\n\n\`\`\`${language.toLowerCase()}\n${code.trim()}\n\`\`\`\n\n`
  );

  normalized = normalized.replace(
    /\*\*([a-zA-Z0-9_+#-]+)\*\*\s*`([\s\S]*?)`/gi,
    (_match, language: string, code: string) =>
      `\n\n\`\`\`${language.toLowerCase()}\n${code.trim()}\n\`\`\`\n\n`
  );

  return normalized;
}

// =====================================================
// TYPING INDICATOR
// =====================================================

function TypingIndicator() {
  return (
    <div className="flex items-center gap-1.5 py-2">
      <span className="h-2 w-2 animate-bounce rounded-full bg-indigo-500" />
      <span className="h-2 w-2 animate-bounce rounded-full bg-indigo-500 [animation-delay:150ms]" />
      <span className="h-2 w-2 animate-bounce rounded-full bg-indigo-500 [animation-delay:300ms]" />
    </div>
  );
}

// =====================================================
// CODE BLOCK WITH COPY BUTTON
// =====================================================

function MarkdownCode({
  className,
  children,
}: {
  className?: string;
  children?: React.ReactNode;
}) {
  const [copied, setCopied] = useState(false);

  const match = /language-([\w-]+)/.exec(className || "");
  const language = match?.[1] || "text";
  const code = String(children ?? "").replace(/\n$/, "");

  if (!className) {
    return (
      <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-sm text-purple-700">
        {children}
      </code>
    );
  }

  const copyCode = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch (error) {
      console.error("Code copy failed:", error);
    }
  };

  return (
    <div className="my-4 w-full overflow-hidden rounded-xl border border-slate-700">
      <div className="flex items-center justify-between bg-slate-800 px-4 py-2">
        <span className="text-xs font-medium capitalize text-slate-300">
          {language}
        </span>

        <button
          onClick={copyCode}
          className="rounded-md px-3 py-1 text-xs text-slate-300 transition hover:bg-slate-700 hover:text-white"
        >
          {copied ? "✓ Copied!" : "Copy code"}
        </button>
      </div>

      <SyntaxHighlighter
        language={language}
        style={oneDark}
        PreTag="div"
        customStyle={{
          margin: 0,
          padding: "16px",
          fontSize: "13px",
          lineHeight: "1.7",
          background: "#0f172a",
        }}
        codeTagProps={{
          style: {
            fontFamily: "Consolas, Monaco, monospace",
          },
        }}
        wrapLongLines
      >
        {code}
      </SyntaxHighlighter>
    </div>
  );
}

// =====================================================
// MAIN HOME COMPONENT
// =====================================================

export default function Home() {
  const [message, setMessage] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [threadId, setThreadId] = useState<string | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [loading, setLoading] = useState(false);
  const [toolStatus, setToolStatus] = useState<string | null>(null);

  // Phase 1 states
  const [searchQuery, setSearchQuery] = useState("");
  const [sortOrder, setSortOrder] = useState<"recent" | "oldest">("recent");
  const [sidebarError, setSidebarError] = useState("");
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");

  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);

  // Inline message editing
  const [editingIndex, setEditingIndex] = useState<number | null>(null);
  const [editDraft, setEditDraft] = useState("");

  // Phase 2: RAG document management & HITL approvals
  const [documents, setDocuments] = useState<UploadedDocument[]>([]);
  const [docUploading, setDocUploading] = useState(false);
  const [docError, setDocError] = useState("");
  const [pendingApproval, setPendingApproval] =
    useState<PendingApproval | null>(null);
  const [approvalSubmitting, setApprovalSubmitting] = useState(false);
  const [approvalError, setApprovalError] = useState("");

  const router = useRouter();
  const [currentUser, setCurrentUser] = useState<AuthUser | null>(null);
  const [authChecking, setAuthChecking] = useState(true);

  const controllerRef = useRef<AbortController | null>(null);
  const chatContainerRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // =====================================================
  // LOAD CONVERSATIONS
  // =====================================================

  const loadConversations = useCallback(
    async (query = searchQuery, order = sortOrder) => {
      try {
        setSidebarError("");

        const endpoint = query.trim()
          ? `/conversations/search?q=${encodeURIComponent(
              query.trim()
            )}&sort=${order}`
          : `/conversations?sort=${order}`;

        const response = await apiFetch(endpoint);

        if (!response.ok) {
          throw new Error("Failed to load conversations");
        }

        const data = await response.json();
        setConversations(data.conversations || []);
      } catch (error) {
        console.error("Conversation loading error:", error);
        setSidebarError(
          "Could not load chats. Check that the backend is running."
        );
      }
    },
    [searchQuery, sortOrder]
  );

  useEffect(() => {
    return () => {
      controllerRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    let active = true;
    void getCurrentUser().then((user) => {
      if (!active) return;
      if (!user) {
        router.replace("/login");
      } else {
        setCurrentUser(user);
        setAuthChecking(false);
      }
    });
    return () => {
      active = false;
    };
  }, [router]);

  const handleLogout = async () => {
    await logoutUser();
    setCurrentUser(null);
    router.replace("/login");
  };

  useEffect(() => {
    if (!currentUser) return;
    const timeout = window.setTimeout(() => {
      void loadConversations(searchQuery, sortOrder);
    }, 250);

    return () => window.clearTimeout(timeout);
  }, [currentUser, searchQuery, sortOrder, loadConversations]);

  // =====================================================
  // RENAME CHAT
  // =====================================================

  const renameChat = async (id: string) => {
    const title = renameDraft.trim();

    if (!title) return;

    try {
      const response = await apiFetch(`/conversations/${id}`, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ title }),
      });

      if (!response.ok) {
        throw new Error("Rename failed");
      }

      setRenamingId(null);
      setRenameDraft("");

      await loadConversations();
    } catch (error) {
      console.error(error);
      setSidebarError("Could not rename this chat. Please try again.");
    }
  };

  // =====================================================
  // PIN / UNPIN CHAT
  // =====================================================

  const togglePin = async (conversation: Conversation) => {
    try {
      const response = await apiFetch(
        `/conversations/${conversation[0]}/pin`,
        {
          method: "PATCH",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            is_pinned: !conversation[4],
          }),
        }
      );

      if (!response.ok) {
        throw new Error("Pin update failed");
      }

      await loadConversations();
    } catch (error) {
      console.error(error);
      setSidebarError("Could not update pinned status.");
    }
  };

  // =====================================================
  // DELETE CHAT
  // =====================================================

  const removeChat = async (conversation: Conversation) => {
    const confirmed = window.confirm(
      `Delete "${conversation[1] || "New Chat"}"? This cannot be undone.`
    );

    if (!confirmed) return;

    try {
      const response = await apiFetch(
        `/conversations/${conversation[0]}`,
        { method: "DELETE" }
      );

      if (!response.ok) {
        throw new Error("Delete failed");
      }

      if (threadId === conversation[0]) {
        setThreadId(null);
        setMessages([]);
        setMessage("");
      }

      await loadConversations();
    } catch (error) {
      console.error(error);
      setSidebarError("Could not delete this chat. Please try again.");
    }
  };

  // =====================================================
  // AUTO SCROLL
  // =====================================================

  useEffect(() => {
    const container = chatContainerRef.current;

    if (container) {
      container.scrollTo({
        top: container.scrollHeight,
        behavior: "auto",
      });
    }
  }, [messages]);

  // =====================================================
  // LOAD DOCUMENTS & PENDING APPROVALS
  // =====================================================

  const loadDocuments = useCallback(async (activeThreadId: string | null) => {
    try {
      setDocError("");
      const url = activeThreadId
        ? `/documents?thread_id=${encodeURIComponent(activeThreadId)}`
        : `/documents`;
      const response = await apiFetch(url);
      if (!response.ok) return;
      const data = await response.json();
      setDocuments(data.documents || []);
    } catch (error) {
      console.error("Failed to load documents:", error);
    }
  }, []);

  const loadPendingApproval = useCallback(async (activeThreadId: string) => {
    try {
      setApprovalError("");
      const response = await apiFetch(
        `/conversations/${encodeURIComponent(
          activeThreadId
        )}/pending-approval`
      );
      if (!response.ok) return;
      const data = await response.json();
      setPendingApproval(data.pending_approval || null);
    } catch (error) {
      console.error("Failed to load pending approval:", error);
    }
  }, []);

  useEffect(() => {
    if (!currentUser) return;
    const timer = window.setTimeout(() => {
      void loadDocuments(threadId);
    }, 0);
    return () => window.clearTimeout(timer);
  }, [currentUser, threadId, loadDocuments]);

  const handleFileUpload = async (file: File) => {
    if (docUploading || loading) return;

    setDocError("");
    setDocUploading(true);

    try {
      let activeThreadId = threadId;

      if (!activeThreadId) {
        const conversationResponse = await apiFetch(
          `/conversations`,
          { method: "POST" }
        );
        if (!conversationResponse.ok) {
          throw new Error("Could not create conversation for document upload.");
        }
        const conversationData = await conversationResponse.json();
        activeThreadId = conversationData.thread_id;
        setThreadId(activeThreadId);
        await loadConversations();
      }

      const formData = new FormData();
      formData.append("file", file);
      if (activeThreadId) {
        formData.append("thread_id", activeThreadId);
      }

      const response = await apiFetch(`/documents/upload`, {
        method: "POST",
        body: formData,
      });

      if (!response.ok) {
        let errorMsg = "Document upload failed.";
        try {
          const errData = await response.json();
          if (errData?.detail) errorMsg = String(errData.detail);
        } catch {
          // ignore
        }
        throw new Error(errorMsg);
      }

      await loadDocuments(activeThreadId);
    } catch (error) {
      setDocError(
        error instanceof Error ? error.message : "Document upload failed."
      );
    } finally {
      setDocUploading(false);
    }
  };

  const deleteDocument = async (documentId: string) => {
    try {
      setDocError("");
      const url = threadId
        ? `/documents/${encodeURIComponent(
            documentId
          )}?thread_id=${encodeURIComponent(threadId)}`
        : `/documents/${encodeURIComponent(documentId)}`;

      const response = await apiFetch(url, { method: "DELETE" });
      if (!response.ok) {
        throw new Error("Could not delete document.");
      }
      await loadDocuments(threadId);
    } catch (error) {
      setDocError(
        error instanceof Error ? error.message : "Could not delete document."
      );
    }
  };

  // =====================================================
  // NEW CHAT
  // =====================================================

  const newChat = () => {
    if (loading) return;

    setEditingIndex(null);
    setEditDraft("");
    setMessages([]);
    setMessage("");
    setThreadId(null);
    setPendingApproval(null);
    setApprovalError("");
    setDocError("");
    setMobileSidebarOpen(false);
  };

  // =====================================================
  // SWITCH CONVERSATION
  // =====================================================

  const switchChat = async (id: string) => {
    if (loading) return;

    setEditingIndex(null);
    setEditDraft("");
    setMobileSidebarOpen(false);

    try {
      const response = await apiFetch(
        `/conversations/${id}`
      );

      if (!response.ok) {
        throw new Error("Failed to load chat history");
      }

      const data = await response.json();

      const stripReasoningTags = (text: string): string =>
        text
          .replace(/<think>[\s\S]*?<\/think>/gi, "")
          .replace(/<think>[\s\S]*$/gi, "")
          .trim();

      const normalizeHistoryContent = (rawContent: unknown): string => {
        if (typeof rawContent === "string") {
          return stripReasoningTags(rawContent);
        }
        if (Array.isArray(rawContent)) {
          return stripReasoningTags(
            rawContent
            .map((part) => {
              if (typeof part === "string") return part;
              if (
                part &&
                typeof part === "object" &&
                "text" in part &&
                typeof (part as { text?: unknown }).text === "string"
              ) {
                return (part as { text: string }).text;
              }
              return "";
            })
            .join("")
          );
        }
        return "";
      };

      const restoredMessages: Message[] = (data.messages || [])
        .map((item: { role: string; content: unknown }) => ({
          role: item.role,
          content: normalizeHistoryContent(item.content),
        }))
        .filter(
          (item: { role: string; content: string }) =>
            item.role !== "tool" &&
            item.role !== "system" &&
            Boolean(item.content.trim())
        )
        .map((item: { role: string; content: string }) => ({
          role: item.role === "human" ? "user" : "assistant",
          content: item.content,
        }));

      setMessages(restoredMessages);
      setThreadId(id);
      setMessage("");
      setDocError("");
      await Promise.all([loadDocuments(id), loadPendingApproval(id)]);
    } catch (error) {
      console.error("Chat history error:", error);
      alert("Could not load conversation.");
    }
  };

  // =====================================================
  // STOP GENERATING
  // =====================================================

  const stopGenerating = () => {
    controllerRef.current?.abort();
  };

  // =====================================================
  // STREAM RESPONSE
  // =====================================================

  const streamResponse = async (
    endpoint: string,
    body: Record<string, unknown>
  ) => {
    const controller = new AbortController();
    controllerRef.current = controller;
    setToolStatus(null);
    setLoading(true);

    try {
      const response = await apiFetch(endpoint, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify(body),
        signal: controller.signal,
      });

      if (!response.ok || !response.body) {
        let errorMessage = "Chat API request failed. Please try again.";
        try {
          const errorData = await response.json();
          if (errorData?.detail) {
            errorMessage = String(errorData.detail);
          }
        } catch {
          // Ignore JSON parse errors on error responses.
        }
        throw new Error(errorMessage);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();

      let buffer = "";
      let receivedContent = false;
      let approvalTriggered = false;

      const processEvent = (event: string) => {
        const dataLine = event
          .split("\n")
          .find((line) => line.startsWith("data: "));

        if (!dataLine) return false;

        const data = dataLine.slice(6).trim();

        if (data === "[DONE]") return true;

        let parsed: {
          error?: unknown;
          status?: string;
          message?: string;
          tool?: string;
          token?: string;
          approval?: PendingApproval;
          citations?: Citation[];
        };

        try {
          parsed = JSON.parse(data);
        } catch {
          console.warn("Ignoring invalid SSE event:", data);
          return false;
        }

        if (parsed.error) {
          throw new Error(String(parsed.error));
        }

        // Display AI, tool, and HITL approval status from the backend.
        if (parsed.status) {
          switch (parsed.status) {
            case "started":
              setToolStatus("AI is thinking...");
              break;

            case "tool_started":
              setToolStatus(parsed.message || `Running ${parsed.tool}...`);
              break;

            case "tool_completed":
              setToolStatus(parsed.message || `${parsed.tool} completed.`);
              if (parsed.citations && parsed.citations.length > 0) {
                setMessages((previous) => {
                  const updated = [...previous];
                  const lastIndex = updated.length - 1;
                  if (lastIndex < 0) return previous;
                  const existing = updated[lastIndex].citations || [];
                  const merged = [...existing];
                  for (const cit of parsed.citations!) {
                    if (
                      !merged.some(
                        (item) =>
                          item.filename === cit.filename &&
                          item.page_number === cit.page_number
                      )
                    ) {
                      merged.push(cit);
                    }
                  }
                  updated[lastIndex] = {
                    ...updated[lastIndex],
                    citations: merged,
                  };
                  return updated;
                });
              }
              break;

            case "approval_required":
              if (parsed.approval) {
                approvalTriggered = true;
                setPendingApproval(parsed.approval);
                setToolStatus("Waiting for human approval...");
              }
              break;

            case "completed":
              setToolStatus(null);
              break;
          }
        }

        if (parsed.token) {
          receivedContent = true;
          setMessages((previous) => {
            const updated = [...previous];
            const lastIndex = updated.length - 1;

            if (lastIndex < 0) return previous;

            updated[lastIndex] = {
              ...updated[lastIndex],
              content: updated[lastIndex].content + parsed.token,
            };

            return updated;
          });
        }

        return false;
      };

      let finished = false;

      try {
        while (!finished) {
          const { value, done } = await reader.read();

          if (done) break;

          buffer += decoder.decode(value, { stream: true });

          const events = buffer.split("\n\n");
          buffer = events.pop() || "";

          for (const event of events) {
            if (processEvent(event)) {
              finished = true;
              break;
            }
          }
        }

        buffer += decoder.decode();

        if (buffer.trim() && !finished) {
          finished = processEvent(buffer);
        }
      } finally {
        try {
          if (!finished) {
            await reader.cancel();
          }
        } catch {
          // Ignore cancel errors on closed/aborted streams.
        }
        try {
          reader.releaseLock();
        } catch {
          // Ignore if already released.
        }
      }

      if (!finished && !receivedContent && !approvalTriggered) {
        throw new Error("Stream ended unexpectedly. Please try again.");
      }

      await loadConversations();
    } catch (error) {
      if (
        error instanceof Error &&
        error.name === "AbortError"
      ) {
        setMessages((previous) => {
          const updated = [...previous];
          const lastIndex = updated.length - 1;

          if (
            lastIndex >= 0 &&
            updated[lastIndex].role === "assistant" &&
            !updated[lastIndex].content
          ) {
            updated[lastIndex] = {
              ...updated[lastIndex],
              content: "Generation stopped.",
            };
          }

          return updated;
        });
      } else {
        console.error("Chat error:", error);

        const errorMessage =
          error instanceof Error && error.message
            ? error.message
            : "Something went wrong. Please try again.";

        setMessages((previous) => {
          const updated = [...previous];
          const lastIndex = updated.length - 1;

          if (lastIndex >= 0) {
            const existingContent = updated[lastIndex].content;
            updated[lastIndex] = {
              ...updated[lastIndex],
              content: existingContent
                ? `${existingContent}\n\n⚠️ ${errorMessage}`
                : errorMessage,
            };
          }

          return updated;
        });
      }
    } finally {
      controllerRef.current = null;
      setToolStatus(null);
      setLoading(false);
    }
  };

  // =====================================================
  // SEND NEW MESSAGE
  // =====================================================

  const sendMessage = async () => {
    if (!message.trim() || loading) return;

    const userMessage = message.trim();
    setMessage("");

    setMessages((previous) => [
      ...previous,
      { role: "user", content: userMessage },
      { role: "assistant", content: "" },
    ]);

    try {
      let activeThreadId = threadId;

      if (!activeThreadId) {
        const conversationResponse = await apiFetch(
          `/conversations`,
          { method: "POST" }
        );

        if (!conversationResponse.ok) {
          throw new Error("Could not create conversation");
        }

        const conversationData = await conversationResponse.json();

        activeThreadId = conversationData.thread_id;
        setThreadId(activeThreadId);
      }

      await streamResponse("/chat/stream", {
        message: userMessage,
        thread_id: activeThreadId,
      });
    } catch (error) {
      console.error("New conversation error:", error);

      setMessages((previous) => {
        const updated = [...previous];
        const lastIndex = updated.length - 1;

        if (lastIndex >= 0) {
          updated[lastIndex] = {
            ...updated[lastIndex],
            content: "Could not start conversation. Please try again.",
          };
        }

        return updated;
      });
    }
  };

  // =====================================================
  // COPY AI RESPONSE
  // =====================================================

  const copyResponse = async (content: string) => {
    try {
      await navigator.clipboard.writeText(content);
      alert("Response copied!");
    } catch (error) {
      console.error("Copy failed:", error);
      alert("Could not copy response.");
    }
  };

  // =====================================================
  // HUMAN-IN-THE-LOOP APPROVAL DECISION
  // =====================================================

  const submitApprovalDecision = async (
    decision: "approved" | "rejected"
  ) => {
    if (!pendingApproval || !threadId || approvalSubmitting || loading) return;

    const approvalId = pendingApproval.id;
    setApprovalError("");
    setApprovalSubmitting(true);

    // Ensure there is an assistant bubble ready to receive the resumed stream.
    setMessages((previous) => {
      const last = previous[previous.length - 1];
      if (last && last.role === "assistant" && !last.content) {
        return previous;
      }
      return [...previous, { role: "assistant", content: "" }];
    });

    try {
      setPendingApproval(null);
      await streamResponse(`/approvals/${encodeURIComponent(approvalId)}/decision`, {
        thread_id: threadId,
        decision,
      });
      await loadDocuments(threadId);
    } catch (error) {
      setApprovalError(
        error instanceof Error
          ? error.message
          : "Could not submit approval decision."
      );
    } finally {
      setApprovalSubmitting(false);
    }
  };

  // =====================================================
  // REGENERATE RESPONSE
  // =====================================================

  const regenerateResponse = async () => {
    if (!threadId || loading || messages.length < 2) return;

    const lastAssistantIndex = messages.length - 1;

    if (messages[lastAssistantIndex].role !== "assistant") return;

    let userIndex = lastAssistantIndex - 1;

    while (
      userIndex >= 0 &&
      messages[userIndex].role !== "user"
    ) {
      userIndex--;
    }

    if (userIndex < 0) return;

    setMessages((previous) => [
      ...previous.slice(0, userIndex + 1),
      { role: "assistant", content: "" },
    ]);

    await streamResponse("/chat/regenerate/stream", {
      thread_id: threadId,
    });
  };

  // =====================================================
  // INLINE MESSAGE EDITING
  // =====================================================

  const startEditing = (index: number) => {
    if (loading) return;

    const currentMessage = messages[index];

    if (!currentMessage || currentMessage.role !== "user") return;

    setEditingIndex(index);
    setEditDraft(currentMessage.content);
  };

  const cancelEditing = () => {
    setEditingIndex(null);
    setEditDraft("");
  };

  const saveEditedMessage = async () => {
    if (loading || editingIndex === null || !threadId) return;

    const cleanedMessage = editDraft.trim();

    if (!cleanedMessage) {
      alert("Message cannot be empty.");
      return;
    }

    const index = editingIndex;
    const userMessageIndex = messages
      .slice(0, index)
      .filter((item) => item.role === "user").length;

    setEditingIndex(null);
    setEditDraft("");

    setMessages((previous) => [
      ...previous.slice(0, index),
      { role: "user", content: cleanedMessage },
      { role: "assistant", content: "" },
    ]);

    await streamResponse("/chat/edit/stream", {
      thread_id: threadId,
      message_index: index,
      user_message_index: userMessageIndex,
      message: cleanedMessage,
    });
  };

  // =====================================================
  // MAIN UI
  // =====================================================

  if (authChecking) {
    return (
      <main className="flex h-screen items-center justify-center bg-[#f5f6fc] p-4">
        <p className="text-sm text-gray-500">Loading AgentDesk...</p>
      </main>
    );
  }

  return (
    <main className="relative flex h-[100dvh] overflow-hidden bg-[#f5f6fc] p-0 md:p-3">

      {/* MOBILE DRAWER BACKDROP */}
      {mobileSidebarOpen && (
        <div
          aria-hidden="true"
          onClick={() => setMobileSidebarOpen(false)}
          className="fixed inset-0 z-30 bg-slate-900/35 backdrop-blur-[1px] md:hidden"
        />
      )}

      {/* SIDEBAR */}

      <aside
        className={`${
          mobileSidebarOpen ? "translate-x-0" : "-translate-x-full"
        } ${
          sidebarOpen ? "md:w-[272px] lg:w-[280px]" : "md:w-0"
        } fixed inset-y-0 left-0 z-40 h-[100dvh] w-[280px] max-w-[85vw] shrink-0 overflow-hidden rounded-r-[24px] border border-white bg-white/95 shadow-2xl transition-all duration-300 md:static md:z-auto md:h-full md:max-w-none md:translate-x-0 md:rounded-l-[24px] md:rounded-r-none md:bg-white/75 md:shadow-none`}
      >
        <div className="flex h-full w-full flex-col overflow-hidden p-4 md:w-[272px] md:p-4 lg:w-[280px]">

          {/* LOGO */}

          <div className="mb-4 flex shrink-0 items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center md:h-11 md:w-11">
                <img
                  src="/agentdesk-logo.png"
                  alt="AgentDesk Logo"
                  className="h-full w-full rounded-xl object-contain"
                />
              </div>

              <span className="text-lg font-bold tracking-wider md:text-xl">
                AGENT<span className="text-indigo-600">DESK</span>
              </span>
            </div>

            <button
              type="button"
              onClick={() => setMobileSidebarOpen(false)}
              aria-label="Close sidebar"
              className="rounded-lg border border-indigo-100 bg-white px-2.5 py-1.5 text-sm text-gray-600 hover:bg-indigo-50 md:hidden"
            >
              ✕
            </button>
          </div>

          {/* SIDEBAR MIDDLE (SEARCH, NAV, DOCS, RECENT CHATS) */}

          <div className="flex min-h-0 flex-1 flex-col overflow-hidden">

            {/* SEARCH */}

            <div className="mb-2 shrink-0 rounded-xl bg-[#e9eafd] px-3 py-1.5">
              <input
                value={searchQuery}
                onChange={(event) => setSearchQuery(event.target.value)}
                placeholder="⌕ Search chats and messages"
                aria-label="Search conversations"
                className="w-full bg-transparent text-sm text-gray-700 outline-none placeholder:text-gray-500"
              />
            </div>

            {/* SORT */}

            <div className="mb-2 flex shrink-0 items-center justify-between px-1">
              <span className="text-[11px] text-gray-400">
                Sort history
              </span>

              <select
                value={sortOrder}
                onChange={(event) =>
                  setSortOrder(
                    event.target.value as "recent" | "oldest"
                  )
                }
                className="rounded-md border-0 bg-transparent text-xs text-gray-600 outline-none"
              >
                <option value="recent">Recent first</option>
                <option value="oldest">Oldest first</option>
              </select>
            </div>

            {/* NEW CHAT */}

            <button
              onClick={newChat}
              disabled={loading}
              className="mb-2 w-full shrink-0 rounded-xl bg-indigo-600 px-3.5 py-2.5 text-left text-sm font-medium text-white shadow-sm hover:bg-indigo-700 disabled:opacity-50"
            >
              ＋ New Chat
            </button>

            {/* NAVIGATION */}

            <div className="grid shrink-0 grid-cols-2 gap-1.5">
              <button className="rounded-xl px-3 py-2 text-left text-xs font-medium text-gray-600 hover:bg-indigo-50">
                ▤ Library
              </button>

              <button className="rounded-xl px-3 py-2 text-left text-xs font-medium text-gray-600 hover:bg-indigo-50">
                ▣ Projects
              </button>
            </div>

            {/* DOCUMENTS (RAG) */}

            <div className="mt-2.5 shrink-0 rounded-xl border border-indigo-100 bg-indigo-50/60 p-2.5">
              <div className="mb-1.5 flex items-center justify-between">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-indigo-900">
                  Documents
                </span>
                <button
                  onClick={() => fileInputRef.current?.click()}
                  disabled={docUploading || loading}
                  className="rounded-md bg-indigo-600 px-2 py-0.5 text-[11px] font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
                >
                  {docUploading ? "Processing..." : "+ Upload"}
                </button>
              </div>

              {docError && (
                <p role="alert" className="mb-1.5 text-[11px] text-red-600">
                  {docError}
                </p>
              )}

              {documents.length === 0 ? (
                <p className="text-[11px] leading-snug text-gray-500">
                  Upload PDF, TXT, or MD files to ask questions about them.
                </p>
              ) : (
                <div className="max-h-24 space-y-1 overflow-x-hidden overflow-y-auto">
                  {documents.map((doc) => (
                    <div
                      key={doc.id}
                      className="flex items-center justify-between gap-2 rounded-lg bg-white/80 px-2 py-1 text-xs"
                    >
                      <div className="min-w-0 flex-1">
                        <p className="truncate font-medium text-gray-700" title={doc.filename}>
                          📄 {doc.filename}
                        </p>
                        <p className="truncate text-[10px] text-gray-400">
                          {doc.file_type.toUpperCase()} · {doc.chunk_count} chunks · {doc.status}
                        </p>
                      </div>
                      <button
                        onClick={() => void deleteDocument(doc.id)}
                        disabled={loading}
                        title="Delete document"
                        className="shrink-0 text-xs text-gray-400 hover:text-red-600 disabled:opacity-40"
                      >
                        ✕
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* CHAT HISTORY HEADER */}

            <div className="mb-1.5 mt-3 flex shrink-0 items-center justify-between px-1">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-gray-400">
                Recent Chats
              </p>

              <button
                onClick={() => void loadConversations()}
                className="text-xs text-gray-400 hover:text-indigo-600"
                title="Refresh conversations"
              >
                ↻
              </button>
            </div>

            {/* CONVERSATION LIST */}

            <div className="min-h-0 flex-1 space-y-1 overflow-x-hidden overflow-y-auto pr-0.5 pb-1">

            {sidebarError && (
              <div
                role="alert"
                className="px-2 py-2 text-xs text-red-600"
              >
                {sidebarError}

                <button
                  onClick={() => void loadConversations()}
                  className="ml-2 font-semibold underline"
                >
                  Retry
                </button>
              </div>
            )}

            {/* PINNED CHATS */}

            {conversations.some((conversation) => conversation[4]) && (
              <>
                <p className="px-2 pb-1 pt-2 text-[10px] font-semibold uppercase tracking-wider text-amber-600">
                  Pinned
                </p>

                {conversations
                  .filter((conversation) => conversation[4])
                  .map((conversation) => (
                    <ConversationItem
                      key={conversation[0]}
                      conversation={conversation}
                      threadId={threadId}
                      loading={loading}
                      renamingId={renamingId}
                      renameDraft={renameDraft}
                      setRenamingId={setRenamingId}
                      setRenameDraft={setRenameDraft}
                      switchChat={switchChat}
                      renameChat={renameChat}
                      togglePin={togglePin}
                      removeChat={removeChat}
                    />
                  ))}
              </>
            )}

            {/* ALL OTHER CHATS */}

            {conversations.some((conversation) => conversation[4]) && (
              <p className="px-2 pb-1 pt-3 text-[10px] font-semibold uppercase tracking-wider text-gray-400">
                All Chats
              </p>
            )}

            {conversations
              .filter((conversation) => !conversation[4])
              .map((conversation) => (
                <ConversationItem
                  key={conversation[0]}
                  conversation={conversation}
                  threadId={threadId}
                  loading={loading}
                  renamingId={renamingId}
                  renameDraft={renameDraft}
                  setRenamingId={setRenamingId}
                  setRenameDraft={setRenameDraft}
                  switchChat={switchChat}
                  renameChat={renameChat}
                  togglePin={togglePin}
                  removeChat={removeChat}
                />
              ))}

            {/* EMPTY STATE */}

            {conversations.length === 0 && !sidebarError && (
              <div className="px-3 py-6 text-center">
                <div className="mb-2 text-2xl">
                  {searchQuery.trim() ? "⌕" : "💬"}
                </div>

                <p className="text-sm text-gray-500">
                  {searchQuery.trim()
                    ? "No chats or messages match your search."
                    : "No conversations yet."}
                </p>

                <p className="mt-1 text-xs text-gray-400">
                  {searchQuery.trim()
                    ? "Try another search term."
                    : "Start a new chat to see it here."}
                </p>
              </div>
            )}
          </div>
          </div>

          {/* SIDEBAR FOOTER */}

          <div className="mt-3 shrink-0 rounded-xl bg-indigo-50 p-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] md:mt-0 md:pb-3">
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold text-indigo-900">
                  {currentUser?.full_name || "AgentDesk AI"}
                </p>
                <p
                  className="truncate text-[11px] text-indigo-600"
                  title={currentUser?.email || ""}
                >
                  {currentUser?.email || "Your intelligent assistant"}
                </p>
              </div>
              <button
                onClick={() => void handleLogout()}
                disabled={loading}
                title="Sign out"
                className="shrink-0 rounded-lg border border-indigo-200 bg-white px-2.5 py-1 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100 disabled:opacity-50"
              >
                Logout
              </button>
            </div>
          </div>
        </div>
      </aside>

      {/* MAIN CHAT AREA */}

      <section className="relative flex min-w-0 flex-1 flex-col overflow-hidden rounded-none border border-white bg-gradient-to-br from-[#edf4fb] via-[#f1efff] to-[#eadbfa] md:rounded-r-[24px]">

        {/* HEADER */}

        <header className="flex h-[64px] shrink-0 items-center justify-between gap-2 px-3 sm:px-6 md:h-[76px] md:px-10">
          <div className="flex min-w-0 items-center gap-2.5 sm:gap-4">
            <button
              type="button"
              onClick={() => {
                if (typeof window !== "undefined" && window.innerWidth < 768) {
                  setMobileSidebarOpen((prev) => !prev);
                } else {
                  setSidebarOpen((prev) => !prev);
                }
              }}
              aria-label="Toggle sidebar"
              className="shrink-0 rounded-lg border border-white bg-white/50 px-3 py-2 text-gray-600 hover:bg-white"
            >
              ☰
            </button>

            <div className="flex min-w-0 items-center gap-2">
              <img
                src="agentdesk-logo.png"
                alt="AgentDesk"
                className="h-9 w-9 shrink-0 rounded-md object-contain md:h-12 md:w-12"
              />
              <span className="truncate text-sm font-medium md:text-base">
                AgentDesk
              </span>
            </div>
          </div>

          <button className="shrink-0 rounded-full border border-white bg-white/50 px-3.5 py-1.5 text-xs text-gray-600 hover:bg-white md:px-5 md:py-2 md:text-sm">
            ↗ Share
          </button>
        </header>

        {/* MESSAGES CONTAINER */}

        <div
          ref={chatContainerRef}
          className="flex flex-1 flex-col overflow-x-hidden overflow-y-auto px-3 sm:px-5"
        >

          {/* WELCOME SCREEN */}

          {messages.length === 0 ? (
            <div className="flex flex-1 flex-col items-center justify-center py-3 md:pb-8 md:pt-0">
              <div className="mb-3 flex h-20 w-20 items-center justify-center sm:mb-5 sm:h-32 sm:w-32 md:h-40 md:w-40">
                <img
                  src="/agentdesk-logo.png"
                  alt="AgentDesk AI Mascot"
                  className="h-full w-full object-contain drop-shadow-xl"
                />
              </div>

              <h1 className="text-center text-xl font-semibold text-gray-900 sm:text-3xl md:text-4xl">
                How can I help you today?
              </h1>

              <p className="mt-1.5 text-center text-xs text-gray-500 sm:mt-3 sm:text-sm">
                Ask anything. Explore ideas. Build something amazing.
              </p>

              <div className="mt-5 grid w-full max-w-sm grid-cols-2 gap-2 sm:mt-9 sm:flex sm:max-w-2xl sm:flex-wrap sm:justify-center sm:gap-3">
                {[
                  "Research a topic",
                  "Write some code",
                  "Explain a concept",
                  "Brainstorm ideas",
                ].map((item) => (
                  <button
                    key={item}
                    onClick={() => setMessage(item)}
                    className="rounded-full border border-white bg-white/55 px-3 py-2 text-[11px] text-gray-600 shadow-sm transition hover:-translate-y-1 hover:bg-white sm:px-4 sm:py-3 sm:text-xs"
                  >
                    ✧ {item}
                  </button>
                ))}
              </div>
            </div>
          ) : (

            /* CHAT MESSAGES */

            <div className="mx-auto w-full max-w-3xl flex-1 space-y-5 py-6 md:space-y-6 md:py-10">
              {messages.map((item, index) => (
                <div
                  key={index}
                  className={`flex ${
                    item.role === "user"
                      ? "justify-end"
                      : "justify-start"
                  }`}
                >
                  <div className="min-w-0 max-w-[92%] sm:max-w-[90%]">
                    <div
                      className={`rounded-2xl px-4 py-3 text-sm leading-7 shadow-sm sm:px-5 sm:py-4 ${
                        item.role === "user"
                          ? "whitespace-pre-wrap break-words rounded-br-sm bg-indigo-600 text-white"
                          : "min-w-0 break-words rounded-bl-sm border border-white bg-white/80 text-gray-800"
                      }`}
                    >
                      {/* USER MESSAGE */}

                      {item.role === "user" ? (
                        editingIndex === index ? (
                          <div className="w-full min-w-0 space-y-3 sm:min-w-[280px]">
                            <textarea
                              autoFocus
                              value={editDraft}
                              onChange={(event) =>
                                setEditDraft(event.target.value)
                              }
                              onKeyDown={(event) => {
                                if (event.key === "Escape") {
                                  cancelEditing();
                                }

                                if (
                                  event.key === "Enter" &&
                                  event.ctrlKey
                                ) {
                                  event.preventDefault();
                                  void saveEditedMessage();
                                }
                              }}
                              disabled={loading}
                              rows={Math.max(
                                3,
                                Math.min(8, editDraft.split("\n").length + 1)
                              )}
                              className="w-full resize-y rounded-xl border border-indigo-200 bg-white p-3 text-sm leading-6 text-gray-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
                              placeholder="Edit your message..."
                            />

                            <div className="flex flex-wrap items-center justify-between gap-3">
                              <span className="text-[11px] text-indigo-100">
                                Ctrl + Enter to save · Esc to cancel
                              </span>

                              <div className="flex shrink-0 items-center gap-2">
                                <button
                                  onClick={cancelEditing}
                                  disabled={loading}
                                  className="rounded-lg border border-white/40 px-3 py-1.5 text-xs text-white transition hover:bg-white/10"
                                >
                                  Cancel
                                </button>

                                <button
                                  onClick={() => void saveEditedMessage()}
                                  disabled={loading || !editDraft.trim()}
                                  className="rounded-lg bg-white px-3 py-1.5 text-xs font-semibold text-indigo-700 transition hover:bg-indigo-50 disabled:opacity-50"
                                >
                                  Save & Regenerate
                                </button>
                              </div>
                            </div>
                          </div>
                        ) : (
                          item.content
                        )
                      ) : (

                        /* ASSISTANT MESSAGE */

                        <>
                          {item.content && (
                            <ReactMarkdown
                              remarkPlugins={[remarkGfm]}
                              components={{
                                h1: ({ children }) => (
                                  <h1 className="mb-3 mt-4 text-2xl font-bold">
                                    {children}
                                  </h1>
                                ),

                                h2: ({ children }) => (
                                  <h2 className="mb-2 mt-4 text-xl font-semibold">
                                    {children}
                                  </h2>
                                ),

                                h3: ({ children }) => (
                                  <h3 className="mb-2 mt-3 text-lg font-semibold">
                                    {children}
                                  </h3>
                                ),

                                p: ({ children }) => (
                                  <p className="mb-3 leading-7 last:mb-0">
                                    {children}
                                  </p>
                                ),

                                ul: ({ children }) => (
                                  <ul className="mb-3 list-disc space-y-1 pl-6">
                                    {children}
                                  </ul>
                                ),

                                ol: ({ children }) => (
                                  <ol className="mb-3 list-decimal space-y-1 pl-6">
                                    {children}
                                  </ol>
                                ),

                                li: ({ children }) => (
                                  <li className="leading-7">
                                    {children}
                                  </li>
                                ),

                                strong: ({ children }) => (
                                  <strong className="font-semibold text-slate-900">
                                    {children}
                                  </strong>
                                ),

                                em: ({ children }) => (
                                  <em className="italic">
                                    {children}
                                  </em>
                                ),

                                code: ({ children, className }) => (
                                  <MarkdownCode className={className}>
                                    {children}
                                  </MarkdownCode>
                                ),

                                pre: ({ children }) => <>{children}</>,

                                blockquote: ({ children }) => (
                                  <blockquote className="my-3 border-l-4 border-purple-400 pl-4 text-slate-600">
                                    {children}
                                  </blockquote>
                                ),

                                table: ({ children }) => (
                                  <div className="my-4 overflow-x-auto">
                                    <table className="w-full border-collapse border border-slate-200 text-sm">
                                      {children}
                                    </table>
                                  </div>
                                ),

                                th: ({ children }) => (
                                  <th className="border border-slate-200 bg-slate-100 px-3 py-2 text-left font-semibold">
                                    {children}
                                  </th>
                                ),

                                td: ({ children }) => (
                                  <td className="border border-slate-200 px-3 py-2">
                                    {children}
                                  </td>
                                ),

                                a: ({ children, href }) => (
                                  <a
                                    href={href}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="text-indigo-600 underline hover:text-indigo-800"
                                  >
                                    {children}
                                  </a>
                                ),

                                hr: () => (
                                  <hr className="my-4 border-slate-200" />
                                ),
                              }}
                            >
                              {normalizeAssistantMarkdown(item.content)}
                            </ReactMarkdown>
                          )}

                          {item.citations && item.citations.length > 0 && (
                            <div className="mt-3 border-t border-slate-200 pt-2">
                              <p className="mb-1 text-[11px] font-semibold text-indigo-700">
                                Uploaded Document Sources:
                              </p>
                              <div className="flex flex-wrap gap-1.5">
                                {item.citations.map((cit, citIdx) => (
                                  <span
                                    key={`${cit.filename}-${cit.page_number ?? "na"}-${citIdx}`}
                                    className="rounded-md bg-indigo-50 px-2 py-0.5 text-[11px] text-indigo-800"
                                  >
                                    📄 {cit.filename}
                                    {cit.page_number !== null &&
                                    cit.page_number !== undefined
                                      ? ` (p. ${cit.page_number})`
                                      : ""}
                                  </span>
                                ))}
                              </div>
                            </div>
                          )}

                          {loading && index === messages.length - 1 && (
                            <div className="mt-3 space-y-2">
                              {toolStatus && (
                                <div className="flex items-center gap-2 rounded-lg bg-indigo-50 px-3 py-2 text-xs text-indigo-700">
                                  <span className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-indigo-500" />
                                  <span className="min-w-0 break-words">{toolStatus}</span>
                                </div>
                              )}
                              <TypingIndicator />
                            </div>
                          )}
                        </>
                      )}
                    </div>

                    {/* MESSAGE ACTIONS */}

                    {!loading && item.content && (
                      <div className="mt-2 flex items-center gap-3 px-2">
                        {item.role === "assistant" && (
                          <>
                            <button
                              onClick={() => void copyResponse(item.content)}
                              title="Copy response"
                              className="text-xs text-gray-500 transition hover:text-indigo-600"
                            >
                              ◫ Copy
                            </button>

                            {index === messages.length - 1 && (
                              <button
                                onClick={() => void regenerateResponse()}
                                title="Regenerate response"
                                className="text-xs text-gray-500 transition hover:text-indigo-600"
                              >
                                ↻ Regenerate
                              </button>
                            )}
                          </>
                        )}

                        {item.role === "user" &&
                          editingIndex !== index && (
                            <button
                              onClick={() => startEditing(index)}
                              disabled={loading || editingIndex !== null}
                              title="Edit message"
                              className="text-xs text-gray-500 transition hover:text-indigo-600 disabled:cursor-not-allowed disabled:opacity-40"
                            >
                              ✎ Edit
                            </button>
                          )}
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* HUMAN-IN-THE-LOOP APPROVAL CARD */}

          {pendingApproval && (
            <div className="mx-auto mb-4 w-full max-w-3xl rounded-2xl border border-amber-300 bg-amber-50/95 p-4 shadow-md">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                  <span className="rounded-full bg-amber-200 px-2.5 py-0.5 text-xs font-semibold text-amber-900">
                    Approval Required
                  </span>
                  <span className="break-all font-mono text-xs text-amber-800">
                    {pendingApproval.tool_name}
                  </span>
                </div>
                <span className="text-xs font-medium capitalize text-amber-700">
                  Status: {pendingApproval.status}
                </span>
              </div>

              <p className="text-sm font-medium text-gray-900">
                {pendingApproval.summary}
              </p>

              {Object.keys(pendingApproval.arguments || {}).length > 0 && (
                <pre className="mt-2 overflow-x-auto rounded-lg bg-white/80 p-2 text-xs text-gray-700">
                  {JSON.stringify(pendingApproval.arguments, null, 2)}
                </pre>
              )}

              {approvalError && (
                <p role="alert" className="mt-2 text-xs text-red-600">
                  {approvalError}
                </p>
              )}

              <div className="mt-3 flex flex-wrap items-center justify-end gap-2">
                <button
                  onClick={() => void submitApprovalDecision("rejected")}
                  disabled={approvalSubmitting || loading}
                  className="rounded-lg border border-red-300 bg-white px-4 py-1.5 text-xs font-semibold text-red-700 hover:bg-red-50 disabled:opacity-50"
                >
                  Reject
                </button>
                <button
                  onClick={() => void submitApprovalDecision("approved")}
                  disabled={approvalSubmitting || loading}
                  className="rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                >
                  {approvalSubmitting ? "Resuming..." : "Approve & Execute"}
                </button>
              </div>
            </div>
          )}

          {/* MESSAGE INPUT */}

          <div className="sticky bottom-0 mx-auto w-full max-w-3xl shrink-0 pt-2 pb-[max(0.5rem,env(safe-area-inset-bottom))] md:bottom-5 md:pt-0 md:pb-3">
            <input
              ref={fileInputRef}
              type="file"
              accept=".pdf,.txt,.md,.markdown"
              className="hidden"
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) {
                  void handleFileUpload(file);
                }
                event.target.value = "";
              }}
            />
            <div className="flex items-center gap-2 rounded-[24px] border border-white bg-white/80 p-2 shadow-xl shadow-indigo-100/60 backdrop-blur-xl sm:gap-3 sm:p-3 md:rounded-[28px]">
              <button
                onClick={() => fileInputRef.current?.click()}
                disabled={docUploading || loading}
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-white text-2xl text-gray-600 shadow-sm hover:bg-indigo-50 disabled:opacity-40 sm:h-10 sm:w-10"
                title="Upload document (PDF, TXT, MD)"
              >
                +
              </button>

              <input
                value={message}
                onChange={(event) => setMessage(event.target.value)}
                onKeyDown={(event) => {
                  if (
                    event.key === "Enter" &&
                    !event.shiftKey
                  ) {
                    event.preventDefault();
                    void sendMessage();
                  }
                }}
                disabled={loading}
                placeholder="Ask AgentDesk anything..."
                className="min-w-0 flex-1 bg-transparent text-base outline-none placeholder:text-gray-400 sm:text-sm"
              />

              <button
                onClick={() => {
                  if (loading) {
                    stopGenerating();
                  } else {
                    void sendMessage();
                  }
                }}
                disabled={!loading && !message.trim()}
                title={loading ? "Stop generating" : "Send message"}
                className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-white transition sm:h-10 sm:w-10 ${
                  loading
                    ? "bg-red-500 hover:bg-red-600"
                    : "bg-indigo-600 hover:bg-indigo-700"
                } disabled:opacity-40`}
              >
                {loading ? "■" : "↑"}
              </button>
            </div>

            <p className="mt-2 text-center text-[10px] text-gray-400 sm:mt-3 sm:text-[11px]">
              AgentDesk AI can make mistakes. Verify important information.
            </p>
          </div>
        </div>
      </section>
    </main>
  );
}

// =====================================================
// CONVERSATION ITEM COMPONENT
// =====================================================

function ConversationItem({
  conversation,
  threadId,
  loading,
  renamingId,
  renameDraft,
  setRenamingId,
  setRenameDraft,
  switchChat,
  renameChat,
  togglePin,
  removeChat,
}: {
  conversation: Conversation;
  threadId: string | null;
  loading: boolean;
  renamingId: string | null;
  renameDraft: string;
  setRenamingId: (id: string | null) => void;
  setRenameDraft: (value: string) => void;
  switchChat: (id: string) => void;
  renameChat: (id: string) => Promise<void>;
  togglePin: (conversation: Conversation) => Promise<void>;
  removeChat: (conversation: Conversation) => Promise<void>;
}) {
  const id = conversation[0];
  const title = conversation[1] || "New Chat";
  const isPinned = Boolean(conversation[4]);
  const isActive = threadId === id;
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!menuOpen) return;
    const handleOutsideClick = (event: MouseEvent) => {
      if (
        menuRef.current &&
        !menuRef.current.contains(event.target as Node)
      ) {
        setMenuOpen(false);
      }
    };
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", handleOutsideClick);
    document.addEventListener("keydown", handleEscape);
    return () => {
      document.removeEventListener("mousedown", handleOutsideClick);
      document.removeEventListener("keydown", handleEscape);
    };
  }, [menuOpen]);

  return (
    <div
      className={`group relative min-w-0 rounded-xl px-2.5 py-2 transition-colors ${
        isActive ? "bg-indigo-100/90" : "hover:bg-indigo-50/90"
      }`}
    >
      {renamingId === id ? (
        <div className="space-y-2">
          <input
            autoFocus
            maxLength={80}
            value={renameDraft}
            onChange={(event) => setRenameDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                void renameChat(id);
              }

              if (event.key === "Escape") {
                setRenamingId(null);
              }
            }}
            className="w-full rounded-md border border-indigo-200 bg-white px-2 py-1 text-xs text-gray-700 outline-none"
          />

          <div className="flex gap-2 text-xs">
            <button
              onClick={() => void renameChat(id)}
              className="font-medium text-indigo-700"
            >
              Save
            </button>

            <button
              onClick={() => setRenamingId(null)}
              className="text-gray-500"
            >
              Cancel
            </button>
          </div>
        </div>
      ) : (
        <div className="flex min-w-0 items-center gap-1.5">
          <button
            onClick={() => switchChat(id)}
            disabled={loading}
            title={title}
            className={`flex min-w-0 flex-1 items-center gap-2 text-left text-[13px] leading-snug ${
              isActive ? "font-medium text-indigo-800" : "text-gray-700"
            }`}
          >
            <span className="shrink-0 text-xs">
              {isPinned ? "📌" : "↗"}
            </span>
            <span className="min-w-0 flex-1 truncate">{title}</span>
          </button>

          <div ref={menuRef} className="relative shrink-0">
            <button
              type="button"
              onClick={(event) => {
                event.stopPropagation();
                setMenuOpen((prev) => !prev);
              }}
              aria-label={`Actions for ${title}`}
              aria-expanded={menuOpen}
              className={`rounded-md px-1.5 py-0.5 text-xs text-gray-500 transition hover:bg-white/80 hover:text-indigo-700 ${
                menuOpen || isActive
                  ? "opacity-100"
                  : "opacity-75 md:opacity-0 md:group-hover:opacity-100 md:group-focus-within:opacity-100"
              }`}
            >
              ⋯
            </button>

            {menuOpen && (
              <div
                role="menu"
                className="absolute right-0 top-full z-30 mt-1 w-28 rounded-xl border border-indigo-100 bg-white p-1 shadow-lg"
              >
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setMenuOpen(false);
                    setRenamingId(id);
                    setRenameDraft(title);
                  }}
                  className="block w-full rounded-lg px-2.5 py-1.5 text-left text-xs text-gray-700 hover:bg-indigo-50 hover:text-indigo-700"
                >
                  Rename
                </button>

                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setMenuOpen(false);
                    void togglePin(conversation);
                  }}
                  className="block w-full rounded-lg px-2.5 py-1.5 text-left text-xs text-gray-700 hover:bg-indigo-50 hover:text-indigo-700"
                >
                  {isPinned ? "Unpin" : "Pin"}
                </button>

                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setMenuOpen(false);
                    void removeChat(conversation);
                  }}
                  className="block w-full rounded-lg px-2.5 py-1.5 text-left text-xs text-red-600 hover:bg-red-50"
                >
                  Delete
                </button>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
