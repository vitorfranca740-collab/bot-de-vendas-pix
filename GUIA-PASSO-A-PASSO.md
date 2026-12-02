# 🚀 Guia passo a passo — do zero até a primeira venda

Tempo estimado: 40 a 60 minutos. Siga na ordem e vá marcando.

> 🔐 **Regra de ouro:** o token do bot, a chave `service_role` do Supabase e o Access Token do Mercado Pago valem dinheiro.
> Nunca mande para ninguém, nunca poste em print e nunca coloque em site público (GitHub etc.).

---

## 1) Criar o bot no Discord

1. Abra https://discord.com/developers/applications → **New Application** → dê o nome da sua marca.
2. Menu **Bot** → **Reset Token** → copie o token (é o `DISCORD_TOKEN`). Só aparece uma vez.
3. Ainda em **Bot**, em *Privileged Gateway Intents*: deixe **tudo desligado** (o bot não usa).
4. Menu **OAuth2 → URL Generator**:
   - Scopes: `bot` e `applications.commands`
   - Bot Permissions: **Manage Channels**, **Manage Roles**, **View Channels**, **Send Messages**, **Embed Links**, **Attach Files**, **Read Message History**, **Manage Messages**
5. Abra o link gerado, escolha o seu servidor e autorize.

## 2) Preparar o servidor

1. Em Discord → Configurações → Avançado → ligue o **Modo desenvolvedor** (para poder copiar IDs).
2. Crie (ou escolha):
   - Cargo da equipe, por exemplo **Admin** (quem tiver "Administrador" também pode usar os comandos da equipe).
   - Uma **categoria** "PEDIDOS" (onde os canais privados dos pedidos serão criados) → botão direito → *Copiar ID da categoria* → `ORDERS_CATEGORY_ID`.
   - Um canal privado **#logs** (só a equipe vê) → `LOGS_CHANNEL_ID`.
   - Um canal **#avaliações** (opcional, público) → `REVIEWS_CHANNEL_ID`.
   - Cargos **Cliente** e **Cliente VIP** (opcionais) → `CUSTOMER_ROLE_ID` e `VIP_ROLE_ID`.
3. ⚠️ Em *Configurações do servidor → Cargos*, **arraste o cargo do bot para CIMA** dos cargos Cliente, VIP e Admin. Sem isso ele não consegue dar cargos.
4. Copie o ID do servidor (botão direito no ícone → *Copiar ID do servidor*) → `GUILD_ID`.

## 3) Criar o banco no Supabase

1. https://supabase.com → **New project** (escolha região **South America (São Paulo)** e guarde a senha do banco).
2. Quando o projeto ficar pronto: menu **SQL Editor → New query**.
3. Abra o arquivo `database/schema.sql` deste projeto, copie **tudo**, cole e clique em **Run**. Deve aparecer *Success*.
   - Pode rodar de novo sem medo: ele só cria o que falta.
4. Menu **Project Settings → API**:
   - **Project URL** → `SUPABASE_URL`
   - Chave **service_role** (clique em *Reveal*) → `SUPABASE_KEY`
   - ❌ **Não** use a chave `anon`.

## 4) Mercado Pago (pagamento automático)

> 💰 **Onde o dinheiro cai?** O bot usa o **Mercado Pago**, que é a carteira da mesma empresa do Mercado Livre. Se você já tem conta no Mercado Livre, normalmente é a mesma conta/login: o valor das vendas cai no **saldo do Mercado Pago** da sua conta, e de lá você transfere para o banco ou usa o saldo.
> ❌ **Nunca** coloque a senha ou o login do Mercado Livre no bot. Ele só precisa do **Access Token** (passo abaixo), que dá acesso apenas a cobranças.

> Sem isso o bot funciona, mas no **modo manual** (a equipe confere o comprovante e confirma em `/pedidos`).

1. Entre em https://www.mercadopago.com.br/developers e crie uma **aplicação** (tipo: *Pagamentos online*).
2. Em **Credenciais de produção**, copie o **Access Token** (começa com `APP_USR-`) → `MP_ACCESS_TOKEN`.
   - Para só testar sem dinheiro de verdade, use o token de teste (`TEST-...`).
3. Sua conta precisa ter **chave Pix cadastrada** e estar com os dados verificados.
4. Mantenha também a sua `PIX_KEY` no `.env`: se o Mercado Pago ficar fora do ar, o bot usa o Pix manual como reserva e avisa a equipe.

## 4.1) Fotos

O bot vem **sem fotos** nos embeds (sem logo e sem banner): fica limpo e leve. A arte da marca continua guardada na pasta `arte-opcional/` caso queira usar depois (hospede a imagem e cole o link em `BRAND_LOGO_URL` / `BRAND_BANNER_URL`).

Opcional, no Discord Developer Portal → seu app → **General Information**: envie `assets/avatar-do-bot-1024.png` como **App Icon**, e em **Bot** use a mesma imagem como avatar. Isso só muda o ícone do bot, não coloca foto nas mensagens.

## 5) Criar o arquivo `.env`

1. Copie `.env.example` para `.env` (mesma pasta do `main.py`).
2. Preencha, sem aspas e sem espaço em volta do `=`:

| Variável | O que colocar |
|---|---|
| `DISCORD_TOKEN` | token do passo 1 |
| `GUILD_ID` | ID do servidor |
| `SUPABASE_URL` / `SUPABASE_KEY` | passo 3 |
| `MP_ACCESS_TOKEN` | passo 4 (vazio = modo manual) |
| `MP_PAYER_EMAIL` | um e-mail seu (o cliente não vê) |
| `PIX_KEY`, `PIX_RECEIVER_NAME`, `PIX_RECEIVER_CITY` | sua chave Pix e nome/cidade sem acento |
| `BRAND_NAME`, `BRAND_COLOR_HEX`, `BRAND_LOGO_URL` | identidade da sua loja |
| `ADMIN_ROLE_NAME` (ou `ADMIN_ROLE_ID`) | cargo da equipe |
| `ORDERS_CATEGORY_ID`, `LOGS_CHANNEL_ID`, `REVIEWS_CHANNEL_ID` | IDs do passo 2 |
| `CUSTOMER_ROLE_ID`, `VIP_ROLE_ID`, `VIP_MIN_ORDERS` | cargos e quantas compras para virar VIP |

Se faltar ou estiver errado, o bot **não liga** e escreve no console exatamente o que corrigir.

## 6) Testar no seu computador (opcional, recomendado)

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate     Linux/Mac: source .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests     # deve terminar com OK
python main.py
```
Procure no console: `✅ Online como ...` e `comando(s) sincronizado(s)`.

## 7) Colocar online 24h na Discloud

1. Rode `python build_zip.py` → gera o `bot.zip` (já com o `.env` dentro, na raiz).
2. Em https://discloud.com → **Adicionar app** → envie o `bot.zip`.
3. Veja os logs: deve aparecer `✅ Online`. Se a RAM faltar, aumente em `discloud.config` (`RAM=`).
4. Atualizações: gere o zip de novo e use *Commit/Upload* no painel.

## 8) Cadastrar produtos e testar ANTES de divulgar

1. No Discord, como equipe: `/adicionar-template` (nome, descrição, preço, link ou chave de entrega).
2. O catálogo já vem com o item de teste de **R$ 1,00** (ativo) e 4 exemplos **desativados** (Bot de Vendas R$ 149,90, Tickets Premium R$ 50,00, Servidor Completo R$ 39,90 e Licença Mensal R$ 29,90). Para vender um deles: `/editar-template` (coloque o seu link de entrega real) e `/toggle-template` (ativar). Se o produto usa chaves: `/adicionar-chaves`.
3. Opcional: `/criar-cupom` (ex.: `BEMVINDO10`, 10%).
4. Com outra conta (ou peça a um amigo): `/comprar` → 🛒 → (cupom) → canal do pedido aparece com Pix.
5. Pague de verdade o R$ 1,00. Em até ~1 minuto: ✅ pedido pago, entrega no canal, pedido de avaliação ⭐, cargo Cliente.
6. Teste `/meus-pedidos`, deixe uma avaliação e depois, como equipe, `/dashboard` e `/fechar-pedido` (a transcrição vai para #logs).
7. Teste também **cancelar** um pedido e `/testar-pix`.
8. Desative o item de teste: `/toggle-template`.

## 9) Começar a vender

- Fixe no canal de vendas uma mensagem explicando: "digite **/comprar**".
- Responda dúvidas pelos canais de pedido; o resto o bot faz.
- Rotina diária: olhe **#logs** e `/dashboard`. Pagamento fora do prazo aparece como alerta para a equipe resolver (reembolso ou entrega manual por `/pedidos`).

## Comandos

**Cliente:** `/comprar`, `/meus-pedidos`
**Equipe:** `/pedidos`, `/dashboard`, `/adicionar-template`, `/editar-template`, `/editar-preco`, `/toggle-template`, `/listar-templates`, `/adicionar-chaves`, `/fechar-pedido`, `/reenviar-entrega`, `/testar-pix`, `/criar-cupom`, `/listar-cupons`, `/toggle-cupom`

## Se algo der errado

| Sintoma | Solução |
|---|---|
| Bot não liga e fala de `.env` | leia a mensagem: ela diz qual variável está errada |
| "Não consegui acessar o Supabase" | confira URL, chave `service_role` e se rodou o `schema.sql` |
| Comandos não aparecem | confira `GUILD_ID`; sem ele pode levar alguns minutos |
| Não cria canal do pedido | permissão *Manage Channels* e acesso à categoria |
| Não dá cargo | cargo do bot precisa estar **acima** de Cliente/VIP |
| Pix não confirma sozinho | confira `MP_ACCESS_TOKEN` (produção) e olhe os logs; o botão 🔄 força a conferência; em último caso `/pedidos` confirma manualmente |
