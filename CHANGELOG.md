# Changelog

Todas as mudanças relevantes deste projeto são documentadas aqui.
O formato segue [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e o projeto usa
[Versionamento Semântico](https://semver.org/lang/pt-BR/).

## [Não lançado]

### Alterado
- CI testa Python 3.11 e 3.12 (o projeto exige 3.11+; a vaga 3.10 não conseguia instalar as dependências fixadas).
- README, CONTRIBUTING e docs/API.md atualizados: Python 3.11+, rotas que faltavam (`/api/public`,
  `/api/dashboard/overview`, filtros `unassigned` e `open_only`) e documentação interativa só em desenvolvimento.
- 27 novos testes de regressão, 6 deles em JavaScript (Node.js; pulados sem ele) (total: 77).

### Removido
- Card de login embutido em `/painel` (HTML, CSS e `login()` em `app.js`): código morto desde que o login passou a
  ficar em `/`.
- Código sem uso: `require_company_access`, `UserLogin` e `TicketFilters`.

### Corrigido
- `/painel`: o card de login aparecia sempre por cima do painel de gestão (`#login-screen` forçava
  `display: flex` e vencia `.screen { display: none }`).
- Busca de tickets, usuários e empresas: `%` e `_` agora são tratados como texto, não como curinga do `LIKE`.
- Portal: com o token vencido, `/dashboard` (e as outras telas) entrava em loop de redirecionamento com o login até
  limpar o armazenamento do navegador. O token inválido agora é descartado ao receber 401. Uma conta desativada que
  ainda tinha token válido também volta ao login, em vez de ficar numa tela pela metade sem botão "Sair".
- `/painel`: datas e o indicador de atraso eram lidos no fuso do navegador, mas a API envia UTC sem "Z"; os valores
  saíam deslocados pelo fuso e o atraso era detectado com horas de diferença. O portal já tratava isso certo.
- `PUT` com `null` explícito em campo obrigatório (`language` do perfil, `is_active` de usuário e empresa,
  `is_internal` de comentário…) gravava `NULL` e passava a quebrar com 500 o login, `GET /me`, a lista de usuários, a de
  empresas ou os comentários do ticket. Agora responde 422 (título, prioridade e categoria nulos deixam de ser 400).
- Login com senha com byte NUL ou acima de 4096 caracteres respondia 500 (agora 401); NUL em senha nova responde 422.
- `GET /api/users/{id}/tickets`: o agente via tickets de outra empresa atribuídos a um colega da sua empresa, que
  `GET /api/tickets/{id}` nega. Agora vale a mesma regra de visibilidade.
- `GET /api/auth/users`: `skip` e `limit` negativos eram aceitos (erro 500 no PostgreSQL); agora 422.
- Tendência de abertura do dashboard: o primeiro dia da série perdia os tickets criados antes da hora atual; agora
  conta o dia inteiro.
- E-mail: título de ticket com quebra de linha impedia o envio e, no monitor de SLA, abortava a verificação inteira
  (os alertas se repetiam a cada ciclo). O assunto agora é normalizado.
- E-mail: o botão "Ver ticket" apontava para `/#ticket-{id}`, que hoje é a tela de login; agora abre
  `/painel#ticket-{id}`.
- Atalho "API" do dashboard (admin) levava a um 404 com a documentação desligada (produção/Vercel); agora só aparece
  quando `/docs` existe.
- Layout em telas estreitas: `/dashboard` e `/painel` rolavam para o lado, e as tabelas do painel eram cortadas em vez
  de rolar. Os cabeçalhos agora quebram linha.
- `/favicon.ico` respondia 404 em toda página; as páginas agora trazem um ícone embutido.

### Segurança
- `?next=` do login aceitava `/\evil.com`, que o navegador trata como `//evil.com` (redirecionamento aberto). O destino
  agora é resolvido como o navegador faz e só vale para o próprio site.
- Chart.js do painel fixado em versão exata, com hash SRI (`integrity`).
- `python-jose` substituído por `PyJWT` e dependências atualizadas (FastAPI, Starlette, python-multipart,
  pydantic e outras): `pip-audit` sem vulnerabilidades conhecidas.
- `APP_ENV=production` faz o app recusar `SECRET_KEY` fraca ou padrão (antes só havia um aviso no log).
- 2 novos testes (total: 42).

## [2.0.0] - 2026-11-13

### Adicionado
- **Trilha de auditoria** (`audit_logs`): criação, alteração, exclusão, mudança de status, atribuição,
  comentários, anexos, login e troca de senha, com diff `antes → depois`, usuário e IP.
- `GET /api/audit` (admin, com filtros e paginação) e `GET /api/tickets/{id}/history` (equipe).
- **Monitor de SLA** em segundo plano: alerta ao responsável ao atingir 75 % do prazo e aviso de
  violação para responsável e admins — cada alerta é enviado uma única vez por ticket.
- `GET /api/tickets/{id}/sla` com o estado atual (`ok`, `warning`, `breached`, `closed`, `no_sla`).
- **Notificações por e-mail** (SMTP) para novo ticket, atribuição, status, comentários e SLA.
  Sem `SMTP_HOST` os e-mails são apenas registrados no log.
- Link direto `/#ticket-{id}` no frontend (usado nos e-mails).
- `GET /health/ready` verificando a conexão com o banco.
- Projeto VS Code (`launch.json`, `tasks.json`, extensões recomendadas), Dockerfile, Docker Compose,
  GitHub Actions (lint + testes + build Docker), `pyproject.toml` com ruff/pytest.
- Documentação: README, API, arquitetura, contribuição, segurança, templates de issue/PR.
- 12 novos testes (total: 31).

### Alterado
- Limite de anexos e extensões permitidas agora vêm do `.env` (`MAX_FILE_SIZE_MB`, `ALLOWED_EXTENSIONS`).
- Cálculo de SLA centralizado em `services/sla_service.py`.

### Corrigido
- `services/*.py` eram **diretórios vazios** com nome de arquivo, não módulos Python.
- Arquivo de upload órfão no disco quando a gravação no banco falhava.
- Imports não utilizados.

## [1.0.0]

- Versão inicial (Fase 1): autenticação JWT, papéis, empresas, tickets, comentários, anexos e dashboard.
