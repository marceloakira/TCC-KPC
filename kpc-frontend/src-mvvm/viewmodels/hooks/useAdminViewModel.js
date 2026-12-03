/**
 * useAdminViewModel - Estado e ações da tela de administração (/admin):
 * criar usuários, atribuir tópicos a anotadores, montar duplas de
 * adjudicação e trocar senhas.
 */
import { useState, useCallback, useEffect, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuthStore } from '../stores/useAuthStore.js';
import { adminService } from '../../models/services/AdminService.js';

export const useAdminViewModel = () => {
  const navigate = useNavigate();
  const authStore = useAuthStore();

  const [users, setUsers] = useState([]);
  const [topics, setTopics] = useState([]);
  const [loading, setLoading] = useState(true);
  // o cadastro não carregou (ex.: usuário sem papel de administrador)
  const [loadFailed, setLoadFailed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const [message, setMessage] = useState(null);
  // senha gerada pelo backend: {username, password}, mostrada uma única vez
  const [revealedPassword, setRevealedPassword] = useState(null);

  const refresh = useCallback(async () => {
    const [userList, topicList] = await Promise.all([
      adminService.listUsers(),
      adminService.listTopics(),
    ]);
    setUsers(userList);
    setTopics(topicList);
  }, []);

  useEffect(() => {
    setLoading(true);
    refresh()
      .catch((e) => {
        setError(e.message);
        setLoadFailed(true);
      })
      .finally(() => setLoading(false));
  }, [refresh]);

  /**
   * Executa uma mudança, recarrega o cadastro e avisa o resultado.
   * Devolve true se deu certo.
   */
  const run = useCallback(async (action, successMessage) => {
    setSaving(true);
    setError(null);
    setMessage(null);
    try {
      const result = await action();
      if (result?.generated_password) {
        setRevealedPassword({
          username: result.username,
          password: result.generated_password,
        });
      }
      await refresh();
      setMessage(successMessage);
      return true;
    } catch (e) {
      setError(e.message);
      return false;
    } finally {
      setSaving(false);
    }
  }, [refresh]);

  const createUser = useCallback((username, password, topicNames) =>
    run(() => adminService.createUser(username, password, topicNames),
      `Usuário ${username} criado.`),
  [run]);

  const assignTopics = useCallback((username, topicNames) =>
    run(() => adminService.assignTopics(username, topicNames),
      `Tópicos atribuídos a ${username}: ${topicNames.join(', ')}.`),
  [run]);

  const assignAdjudication = useCallback((username, topic, annotators) =>
    run(() => adminService.assignAdjudication(username, topic, annotators),
      `${username} adjudica ${topic} entre ${annotators.join(' e ')}.`),
  [run]);

  const resetPassword = useCallback((username, password) =>
    run(() => adminService.resetPassword(username, password),
      `Senha de ${username} trocada.`),
  [run]);

  /** Anotadores de cada tópico: {topic: [username, ...]} */
  const annotatorsByTopic = useMemo(() => {
    const result = {};
    users.forEach((user) => {
      user.annotator_topics.forEach((topic) => {
        (result[topic] = result[topic] || []).push(user.username);
      });
    });
    return result;
  }, [users]);

  return {
    // estado
    users,
    topics,
    annotatorsByTopic,
    loading,
    loadFailed,
    saving,
    error,
    message,
    revealedPassword,
    currentUser: authStore.user,

    // ações
    createUser,
    assignTopics,
    assignAdjudication,
    resetPassword,
    onDismissPassword: () => setRevealedPassword(null),
    onDismissError: () => setError(null),
    onDismissMessage: () => setMessage(null),
    onBack: () => navigate('/topics'),
    onLogout: () => {
      authStore.logout();
      navigate('/');
    },
  };
};
