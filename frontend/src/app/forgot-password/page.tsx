"use client";

import { useState } from "react";
import Link from "next/link";
import { requestPasswordReset } from "@/lib/auth";

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [statusMessage, setStatusMessage] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (submitting) return;
    setError("");
    setStatusMessage("");

    if (!email.trim()) {
      setError("Please enter your email address.");
      return;
    }

    setSubmitting(true);
    try {
      const msg = await requestPasswordReset(email.trim());
      setStatusMessage(msg);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Request failed.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="flex min-h-screen items-center justify-center bg-gradient-to-br from-[#edf4fb] via-[#f1efff] to-[#eadbfa] p-4">
      <div className="w-full max-w-md rounded-3xl border border-white bg-white/85 p-8 shadow-xl shadow-indigo-100/60 backdrop-blur-xl">
        <h1 className="text-center text-xl font-semibold text-gray-900">
          Reset your password
        </h1>
        <p className="mt-1 text-center text-xs text-gray-500">
          Enter your email to receive a password reset token
        </p>

        {statusMessage && (
          <div className="mt-4 rounded-xl bg-emerald-50 px-4 py-2.5 text-xs text-emerald-700">
            {statusMessage}
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="mt-4 rounded-xl bg-red-50 px-4 py-2.5 text-xs text-red-700"
          >
            {error}
          </div>
        )}

        <form onSubmit={(e) => void handleSubmit(e)} className="mt-6 space-y-4">
          <div>
            <label className="mb-1 block text-xs font-medium text-gray-700">
              Email
            </label>
            <input
              type="email"
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              disabled={submitting}
              placeholder="you@example.com"
              className="w-full rounded-xl border border-indigo-100 bg-white px-4 py-2.5 text-sm text-gray-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
            />
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-xl bg-indigo-600 py-2.5 text-sm font-semibold text-white shadow-md transition hover:bg-indigo-700 disabled:opacity-50"
          >
            {submitting ? "Sending..." : "Send reset instructions"}
          </button>
        </form>

        <div className="mt-6 flex items-center justify-between text-xs text-gray-500">
          <Link href="/login" className="text-indigo-600 hover:underline">
            Back to sign in
          </Link>
          <Link href="/reset-password" className="text-indigo-600 hover:underline">
            Have a token?
          </Link>
        </div>
      </div>
    </main>
  );
}
