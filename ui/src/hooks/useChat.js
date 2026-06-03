/**
 * useChat — TanStack Mutation + local state for the chat layer.
 *
 * Manages:
 *   - sessionId (persists within component lifetime)
 *   - chatHistory (local array of {role, content, data} turns)
 *   - isThinking (loading state during API call)
 *   - sendMessage() mutation
 */

import { useState, useCallback } from 'react'
import { useMutation } from '@tanstack/react-query'
import { chatApi } from '../api/endpoints.js'

export function useChat(workspaceId) {
  const [sessionId, setSessionId] = useState(null)
  const [chatHistory, setChatHistory] = useState([])

  const mutation = useMutation({
    mutationFn: ({ message }) =>
      chatApi.send(workspaceId, { message, session_id: sessionId }),

    onMutate: ({ message }) => {
      // Optimistically add user message
      setChatHistory(prev => [...prev, {
        id: Date.now() + '-user',
        role: 'user',
        message,
      }])
    },

    onSuccess: (data) => {
      // Persist session ID from first response
      if (data.session_id && !sessionId) {
        setSessionId(data.session_id)
      }
      // Add assistant response
      setChatHistory(prev => [...prev, {
        id: data.turn_id,
        role: 'assistant',
        message: data.message,
        result_type: data.result_type,
        files: data.files || [],
        action_preview: data.action_preview || null,
        intent: data.intent,
        retrieval_diagnostics: data.retrieval_diagnostics,
        llm_enhanced: data.llm_enhanced,
      }])
    },

    onError: (error) => {
      setChatHistory(prev => [...prev, {
        id: Date.now() + '-error',
        role: 'assistant',
        message: `Error: ${error?.message || 'Something went wrong. Please try again.'}`,
        result_type: 'error',
        files: [],
        action_preview: null,
      }])
    },
  })

  const sendMessage = useCallback((message) => {
    if (!message.trim() || mutation.isPending) return
    mutation.mutate({ message: message.trim() })
  }, [mutation])

  const clearHistory = useCallback(() => {
    setChatHistory([])
    setSessionId(null)
  }, [])

  return {
    chatHistory,
    sendMessage,
    clearHistory,
    isThinking: mutation.isPending,
    sessionId,
  }
}
