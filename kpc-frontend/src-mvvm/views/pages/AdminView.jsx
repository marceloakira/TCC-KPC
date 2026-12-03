/**
 * AdminView.jsx - Tela de administração do cadastro (/admin)
 * UI pura: recebe estado e ações do useAdminViewModel.
 */
import React, { useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  InputLabel,
  ListItemText,
  MenuItem,
  Select,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material';
import { MainLayout } from '../layouts/index.js';

const USERNAME_HELP = 'De 3 a 32 letras minúsculas, números, "_" ou "-".';
const PASSWORD_HELP =
  'Deixe em branco para gerar uma senha aleatória. Se digitar, use pelo menos 8 caracteres.';

/** Tópicos que o usuário já tem, como anotador ou adjudicador */
const userTopics = (user) => [
  ...user.annotator_topics,
  ...user.adjudications.map((adjudication) => adjudication.topic),
];

/** Escolha de vários tópicos; os sem embeddings aparecem desabilitados */
const TopicMultiSelect = ({ id, label, topics, value, onChange, disabled }) => (
  <FormControl fullWidth disabled={disabled}>
    <InputLabel id={`${id}-label`}>{label}</InputLabel>
    <Select
      labelId={`${id}-label`}
      multiple
      value={value}
      label={label}
      onChange={(event) => onChange(event.target.value)}
      renderValue={(selected) => (
        <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5 }}>
          {selected.map((topic) => <Chip key={topic} label={topic} size="small" />)}
        </Box>
      )}
    >
      {topics.map((topic) => (
        <MenuItem key={topic.name} value={topic.name} disabled={!topic.has_embeddings}>
          <Checkbox checked={value.includes(topic.name)} size="small" />
          <ListItemText
            primary={topic.name}
            secondary={topic.has_embeddings ? null : 'sem embeddings: ainda não pode ser atribuído'}
          />
        </MenuItem>
      ))}
    </Select>
  </FormControl>
);

const NewUserForm = ({ topics, saving, onCreate }) => {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [selectedTopics, setSelectedTopics] = useState([]);

  const submit = async (event) => {
    event.preventDefault();
    const created = await onCreate(username.trim(), password, selectedTopics);
    if (created) {
      setUsername('');
      setPassword('');
      setSelectedTopics([]);
    }
  };

  return (
    <Box component="form" onSubmit={submit} sx={{ mb: 4 }} autoComplete="off">
      <Typography variant="h6" component="h3" gutterBottom>
        Novo usuário
      </Typography>
      <Stack direction={{ xs: 'column', md: 'row' }} spacing={2} alignItems="flex-start">
        <TextField
          label="Usuário"
          value={username}
          onChange={(event) => setUsername(event.target.value)}
          helperText={USERNAME_HELP}
          required
          fullWidth
          inputProps={{ autoComplete: 'off', autoCapitalize: 'none' }}
        />
        <TextField
          label="Senha (opcional)"
          type="password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          helperText={PASSWORD_HELP}
          fullWidth
          inputProps={{ autoComplete: 'new-password' }}
        />
        <TopicMultiSelect
          id="new-user-topics"
          label="Tópicos como anotador"
          topics={topics}
          value={selectedTopics}
          onChange={setSelectedTopics}
        />
        <Button
          type="submit"
          variant="contained"
          disabled={saving || !username.trim()}
          sx={{ minWidth: 120, height: 56, flexShrink: 0 }}
        >
          Criar
        </Button>
      </Stack>
    </Box>
  );
};

const UsersTable = ({ users, onOpen }) => (
  <Box>
    <Typography variant="h6" component="h3" gutterBottom>
      Usuários ({users.length})
    </Typography>
    <TableContainer>
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Usuário</TableCell>
            <TableCell>Anotador em</TableCell>
            <TableCell>Adjudica</TableCell>
            <TableCell align="right">Ações</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {users.map((user) => (
            <TableRow key={user.username} hover>
              <TableCell>
                <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                  <Typography variant="body2" sx={{ fontWeight: 500 }}>
                    {user.username}
                  </Typography>
                  {user.is_admin && <Chip label="admin" size="small" color="primary" variant="outlined" />}
                  {user.missing_files.length > 0 && (
                    <Chip
                      label={`arquivo faltando: ${user.missing_files.join(', ')}`}
                      size="small"
                      color="warning"
                    />
                  )}
                </Stack>
              </TableCell>
              <TableCell>
                <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5 }}>
                  {user.annotator_topics.length === 0 && (
                    <Typography variant="body2" color="text.secondary">—</Typography>
                  )}
                  {user.annotator_topics.map((topic) => (
                    <Chip key={topic} label={topic} size="small" />
                  ))}
                </Box>
              </TableCell>
              <TableCell>
                <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5 }}>
                  {user.adjudications.length === 0 && (
                    <Typography variant="body2" color="text.secondary">—</Typography>
                  )}
                  {user.adjudications.map((adjudication) => (
                    <Chip
                      key={adjudication.topic}
                      label={`${adjudication.topic}: ${adjudication.annotators.join(' × ')}`}
                      size="small"
                      color="secondary"
                      variant="outlined"
                    />
                  ))}
                </Box>
              </TableCell>
              <TableCell align="right">
                <Stack direction="row" spacing={1} justifyContent="flex-end">
                  <Button size="small" variant="outlined" onClick={() => onOpen('topics', user)}>
                    Tópicos
                  </Button>
                  <Button size="small" variant="outlined" onClick={() => onOpen('adjudication', user)}>
                    Adjudicação
                  </Button>
                  <Button size="small" variant="outlined" onClick={() => onOpen('password', user)}>
                    Senha
                  </Button>
                </Stack>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  </Box>
);

const TopicsDialog = ({ user, topics, saving, onClose, onAssign }) => {
  const [selected, setSelected] = useState([]);
  const owned = userTopics(user);
  const available = topics.filter((topic) => !owned.includes(topic.name));

  const submit = async () => {
    if (await onAssign(user.username, selected)) onClose();
  };

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>Tópicos de {user.username} como anotador</DialogTitle>
      <DialogContent>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Cada tópico ganha um arquivo de anotação em branco. Os que o usuário já tem não aparecem.
        </Typography>
        {available.length === 0 ? (
          <Alert severity="info">Não há outros tópicos para atribuir a este usuário.</Alert>
        ) : (
          <Box sx={{ pt: 1 }}>
            <TopicMultiSelect
              id="assign-topics"
              label="Tópicos"
              topics={available}
              value={selected}
              onChange={setSelected}
            />
          </Box>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancelar</Button>
        <Button variant="contained" onClick={submit} disabled={saving || selected.length === 0}>
          Atribuir
        </Button>
      </DialogActions>
    </Dialog>
  );
};

const AdjudicationDialog = ({ user, annotatorsByTopic, saving, onClose, onAssign }) => {
  const [topic, setTopic] = useState('');
  const [annotator1, setAnnotator1] = useState('');
  const [annotator2, setAnnotator2] = useState('');

  const owned = userTopics(user);
  // tópicos com dois anotadores, além do próprio usuário, que ele ainda não tem
  const eligible = Object.keys(annotatorsByTopic)
    .filter((name) => !owned.includes(name))
    .filter((name) => annotatorsByTopic[name].filter((a) => a !== user.username).length >= 2)
    .sort();
  const annotators = topic
    ? annotatorsByTopic[topic].filter((annotator) => annotator !== user.username)
    : [];

  const chooseTopic = (value) => {
    setTopic(value);
    setAnnotator1('');
    setAnnotator2('');
  };

  const submit = async () => {
    if (await onAssign(user.username, topic, [annotator1, annotator2])) onClose();
  };

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>{user.username} como adjudicador</DialogTitle>
      <DialogContent>
        {eligible.length === 0 ? (
          <Alert severity="info" sx={{ mt: 1 }}>
            Nenhum tópico tem dois anotadores além de {user.username}. Atribua o tópico a dois
            anotadores primeiro, no botão "Tópicos" de cada um.
          </Alert>
        ) : (
          <Stack spacing={2} sx={{ pt: 1 }}>
            <FormControl fullWidth>
              <InputLabel id="adjudication-topic-label">Tópico</InputLabel>
              <Select
                labelId="adjudication-topic-label"
                value={topic}
                label="Tópico"
                onChange={(event) => chooseTopic(event.target.value)}
              >
                {eligible.map((name) => <MenuItem key={name} value={name}>{name}</MenuItem>)}
              </Select>
            </FormControl>
            <FormControl fullWidth disabled={!topic}>
              <InputLabel id="annotator1-label">Anotador 1 (referência)</InputLabel>
              <Select
                labelId="annotator1-label"
                value={annotator1}
                label="Anotador 1 (referência)"
                onChange={(event) => setAnnotator1(event.target.value)}
              >
                {annotators.filter((a) => a !== annotator2).map((a) => (
                  <MenuItem key={a} value={a}>{a}</MenuItem>
                ))}
              </Select>
            </FormControl>
            <FormControl fullWidth disabled={!topic}>
              <InputLabel id="annotator2-label">Anotador 2</InputLabel>
              <Select
                labelId="annotator2-label"
                value={annotator2}
                label="Anotador 2"
                onChange={(event) => setAnnotator2(event.target.value)}
              >
                {annotators.filter((a) => a !== annotator1).map((a) => (
                  <MenuItem key={a} value={a}>{a}</MenuItem>
                ))}
              </Select>
            </FormControl>
            <Typography variant="body2" color="text.secondary">
              Na tela do adjudicador, a numeração dos clusters do anotador 2 é alinhada à do
              anotador 1.
            </Typography>
          </Stack>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancelar</Button>
        <Button
          variant="contained"
          onClick={submit}
          disabled={saving || !topic || !annotator1 || !annotator2}
        >
          Atribuir
        </Button>
      </DialogActions>
    </Dialog>
  );
};

const PasswordDialog = ({ user, saving, onClose, onReset }) => {
  const [password, setPassword] = useState('');

  const submit = async () => {
    if (await onReset(user.username, password)) onClose();
  };

  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>Nova senha para {user.username}</DialogTitle>
      <DialogContent>
        <Box component="form" autoComplete="off" sx={{ pt: 1 }} onSubmit={(e) => { e.preventDefault(); submit(); }}>
          <TextField
            label="Nova senha (opcional)"
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            helperText={PASSWORD_HELP}
            fullWidth
            inputProps={{ autoComplete: 'new-password' }}
          />
        </Box>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancelar</Button>
        <Button variant="contained" onClick={submit} disabled={saving}>
          {password ? 'Trocar senha' : 'Gerar senha'}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

const RevealedPasswordDialog = ({ revealed, onClose }) => {
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(revealed.password);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  const close = () => {
    setCopied(false);
    onClose();
  };

  return (
    <Dialog open onClose={close} fullWidth maxWidth="sm">
      <DialogTitle>Senha gerada para {revealed.username}</DialogTitle>
      <DialogContent>
        <Alert severity="warning" sx={{ mb: 2 }}>
          Copie agora: esta senha não será mostrada de novo. Envie para a pessoa por um canal
          privado.
        </Alert>
        <Box
          sx={{
            fontFamily: 'Consolas, "Cascadia Mono", monospace',
            fontSize: '1.25rem',
            p: 2,
            borderRadius: 1,
            backgroundColor: 'grey.100',
            textAlign: 'center',
            userSelect: 'all',
            wordBreak: 'break-all',
          }}
        >
          {revealed.password}
        </Box>
      </DialogContent>
      <DialogActions>
        <Button onClick={copy}>{copied ? 'Copiada' : 'Copiar senha'}</Button>
        <Button variant="contained" onClick={close}>Fechar</Button>
      </DialogActions>
    </Dialog>
  );
};

const AdminView = ({
  users,
  topics,
  annotatorsByTopic,
  loading,
  loadFailed,
  saving,
  error,
  message,
  revealedPassword,
  currentUser,
  createUser,
  assignTopics,
  assignAdjudication,
  resetPassword,
  onDismissPassword,
  onDismissError,
  onDismissMessage,
  onBack,
  onLogout,
}) => {
  // janela aberta: {type: 'topics' | 'adjudication' | 'password', user}
  const [dialog, setDialog] = useState(null);
  const closeDialog = () => setDialog(null);

  return (
    <MainLayout
      title="Administração"
      user={currentUser}
      onLogout={onLogout}
      onNavigateHome={onBack}
      breadcrumbs={[
        { label: 'Seleção de Tópico', href: '/' },
        { label: 'Administração' },
      ]}
      actions={<Button color="inherit" onClick={onBack}>Tópicos</Button>}
    >
      {error && <Alert severity="error" onClose={onDismissError} sx={{ mb: 3 }}>{error}</Alert>}
      {message && <Alert severity="success" onClose={onDismissMessage} sx={{ mb: 3 }}>{message}</Alert>}

      {loading && (
        <Box sx={{ textAlign: 'center', py: 6 }}>
          <CircularProgress />
        </Box>
      )}
      {!loading && !loadFailed && (
        <>
          <NewUserForm topics={topics} saving={saving} onCreate={createUser} />
          <UsersTable users={users} onOpen={(type, user) => setDialog({ type, user })} />
        </>
      )}

      {dialog?.type === 'topics' && (
        <TopicsDialog
          user={dialog.user}
          topics={topics}
          saving={saving}
          onClose={closeDialog}
          onAssign={assignTopics}
        />
      )}
      {dialog?.type === 'adjudication' && (
        <AdjudicationDialog
          user={dialog.user}
          annotatorsByTopic={annotatorsByTopic}
          saving={saving}
          onClose={closeDialog}
          onAssign={assignAdjudication}
        />
      )}
      {dialog?.type === 'password' && (
        <PasswordDialog
          user={dialog.user}
          saving={saving}
          onClose={closeDialog}
          onReset={resetPassword}
        />
      )}
      {revealedPassword && (
        <RevealedPasswordDialog revealed={revealedPassword} onClose={onDismissPassword} />
      )}
    </MainLayout>
  );
};

export default AdminView;
