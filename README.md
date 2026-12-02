# 🛍️ White-Label Store Bot — Discord + Pix + Supabase + Discloud

> ## 🆕 Versão 2
> Pix **automático** via Mercado Pago (sem webhook) • cartão/boleto por link • cupons de desconto • avaliações ⭐ •
> transcrição do atendimento nos logs • `/meus-pedidos` com reentrega • cargo Cliente e VIP • proteção contra abuso •
> alerta de pagamento fora do prazo • modo manual de reserva.
> **Comece por [GUIA-PASSO-A-PASSO.md](GUIA-PASSO-A-PASSO.md).**

Bot de vendas de templates e sistemas para Discord, com pagamento **Pix Copia e Cola (BR Code válido)**,
**canal privado por pedido**, **entrega automática** no canal e **painel financeiro**.
Toda a identidade (nome, cor, logo, rodapé, Pix, cargo admin) vem do `.env`: troque e revenda para qualquer marca.

---

## ✨ O que ele faz

| Comando | Quem usa | O que faz |
|---|---|---|
| `/comprar` | Todos | Catálogo paginado (◀️ ▶️) com preço, versão e licença. Botão **🛒 Comprar**. |
| `/pedidos` | Equipe | Painel de pedidos (1 por página, filtro por status): **✅ Confirmar**, **❌ Cancelar** (com motivo), **🔁 Reenviar entrega**. |
| `/dashboard` | Equipe | Vendas e receita: 24h, 7 dias, 30 dias, total, ticket médio, pendentes/cancelados e ranking. |
| `/adicionar-template` | Equipe | Cadastra template direto do Discord. |
| `/editar-template` · `/editar-preco` | Equipe | Edita qualquer campo / só o preço (com autocomplete). |
| `/toggle-template` | Equipe | Ativa/desativa no catálogo **sem apagar histórico**. |
| `/listar-templates` | Equipe | Lista tudo com preço, versão e estoque de chaves. |
| `/adicionar-chaves` | Equipe | Cadastra chaves/licenças (uma por linha) para produtos que entregam chave única. |
| `/fechar-pedido` | Equipe | Dentro do canal do pedido: **arquivar** ou **apagar** o canal. |
| `/reenviar-entrega` | Equipe | Reenvia a entrega do pedido do canal. |
| `/testar-pix` | Equipe | Gera um Pix de teste com a sua config para conferir no app do banco. |

### Fluxo ponta a ponta
1. Cliente usa `/comprar` → navega → **🛒 Comprar**.
2. Bot cria o **canal privado** `pedido-N-usuario` (visível só ao cliente, ao bot e à equipe), registra o pedido e envia o **Pix Copia e Cola + QR Code**, com botões **📋 Copiar Pix**, **✅ Já paguei** (avisa a equipe) e **🛑 Cancelar pedido**.
3. Cliente paga e manda o comprovante no canal.
4. Equipe usa `/pedidos` → **✅ Confirmar Pagamento**.
5. Bot marca como pago, **entrega o link/instruções/chave no próprio canal** (sem DM) e renomeia o canal para `pago-N-usuario`.
6. `/dashboard` já mostra a venda. `/fechar-pedido` organiza o canal depois.

### Recursos de confiabilidade
- **Sem clique duplo / race condition:** `defer` imediato + troca de status **atômica no banco** (só confirma/cancela quem ainda está `pending`).
- **Sem vender sem entregar:** produto com chave e estoque zerado → a confirmação é desfeita e a equipe é avisada.
- **Entrega que falha não se perde:** fica marcada como `failed` e pode ser reenviada.
- **Botões persistentes:** continuam funcionando mesmo após reiniciar o bot.
- **Expiração automática** de pedidos não pagos (`ORDER_EXPIRE_HOURS`) e limpeza de canais cancelados.
- **Logs** no console, na tabela `event_logs` e (opcional) em um canal do Discord.
- **Erros tratados** (permissão do bot, Discord API, Supabase fora do ar) com mensagens claras e código de erro no log.
- **Nenhuma intent privilegiada** necessária.

---

## 🗂️ Estrutura do projeto

```
whitelabel-bot/
├── main.py                    # entrypoint: logging, config, banco, cogs, views persistentes
├── config.py                  # identidade White-Label + validação do .env
├── requirements.txt
├── discloud.config
├── .env.example
├── build_zip.py               # gera o bot.zip correto para a Discloud
├── database/
│   ├── schema.sql             # SQL idempotente (tabelas, índices, RLS, exemplos)
│   └── supabase_client.py     # TODO acesso ao banco fica aqui
├── services/
│   ├── pix_generator.py       # BR Code EMV + CRC16-CCITT + validador
│   ├── order_service.py       # regras: criar, confirmar+entregar, cancelar, expirar, encerrar
│   ├── stats_service.py       # cálculo do /dashboard
│   ├── qr_service.py          # QR Code do Pix (opcional)
│   └── log_service.py         # console + banco + canal de logs
├── cogs/
│   ├── store.py               # /comprar + expiração automática
│   └── admin.py               # /pedidos, /dashboard, catálogo, chaves, fechar pedido…
├── views/
│   ├── catalog_view.py        # catálogo paginado
│   ├── orders_view.py         # painel /pedidos
│   └── order_channel_view.py  # botões do canal privado (persistentes)
├── utils/                     # embeds, formatação, checks, respostas
└── tests/                     # testes do Pix (CRC16, payload) e do dashboard
```

---

## 🚀 Passo a passo do zero ao ar

### 1) Criar o bot no Discord Developer Portal
1. Acesse <https://discord.com/developers/applications> → **New Application**.
2. Menu **Bot** → **Reset Token** → copie o token (vai em `DISCORD_TOKEN`).
3. **Intents:** este bot **não precisa** de nenhuma intent privilegiada. Pode deixar todas desligadas.
4. **OAuth2 → URL Generator**:
   - Scopes: `bot` e `applications.commands`
   - Bot Permissions: **Manage Channels**, **Manage Roles**, **View Channels**, **Send Messages**, **Embed Links**, **Attach Files**, **Read Message History**, **Manage Messages**
5. Abra o link gerado e adicione o bot ao seu servidor.
6. **Importante:** no servidor, arraste o cargo do bot **acima** do cargo da equipe (Configurações > Cargos), senão ele não consegue dar permissão no canal do pedido.

### 2) Preparar o servidor
- Crie o cargo da equipe (ex.: `Admin`) e dê a quem vai aprovar pedidos. O nome deve ser igual ao `ADMIN_ROLE_NAME` (ou use `ADMIN_ROLE_ID`).
- (Opcional) Crie uma **categoria** “Pedidos” e uma sala `#logs-loja` só para a equipe.
- Ative **Modo Desenvolvedor** (Config. > Avançado) → botão direito → **Copiar ID** para pegar `GUILD_ID`, `ORDERS_CATEGORY_ID`, `LOGS_CHANNEL_ID` e `ADMIN_ROLE_ID`.
- Dê ao bot acesso à categoria de pedidos (Permissões da categoria → adicionar o bot com *Gerenciar Canais*).

### 3) Supabase (banco de dados)
1. Crie conta e um projeto em <https://supabase.com> (plano gratuito serve).
2. Abra **SQL Editor → New query**, cole **todo** o conteúdo de `database/schema.sql` e clique **Run**.
   É seguro rodar mais de uma vez: não apaga dados.
3. Vá em **Project Settings → API** e copie:
   - **Project URL** → `SUPABASE_URL`
   - Chave **`service_role`** → `SUPABASE_KEY`
   > As tabelas têm RLS ligado e sem policies públicas: só a `service_role` acessa. **Nunca** publique essa chave.
4. Em **Table Editor → products** já existem templates de exemplo (incluindo um de **R$ 1,00** para teste). Troque os `delivery_url` de exemplo pelos seus links reais (ou edite com `/editar-template`).

### 4) Configurar o `.env`
```bash
cp .env.example .env     # no Windows: copie e renomeie o arquivo
```
Preencha pelo menos: `DISCORD_TOKEN`, `SUPABASE_URL`, `SUPABASE_KEY`, `PIX_KEY`, `PIX_RECEIVER_NAME`, `PIX_RECEIVER_CITY`.
Para **white-label**, ajuste `BRAND_NAME`, `BRAND_FOOTER`, `BRAND_COLOR_HEX`, `BRAND_LOGO_URL`.

### 5) Testar no seu computador (opcional, recomendado)
```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m unittest discover -s tests -t .   # testes do Pix e do dashboard
python main.py
```
Procure no console: `✅ Online como …`. Se faltar algo no `.env`, o bot lista exatamente o que corrigir.

### 6) Deploy na Discloud
1. Gere o zip **com os arquivos na raiz** (sem pasta por fora):
   ```bash
   python build_zip.py
   ```
   Isso cria `bot.zip` com `main.py`, `config.py`, `requirements.txt`, `discloud.config`, `.env` e as pastas `cogs/ database/ services/ utils/ views/`.
   > Fazendo manualmente: selecione **o conteúdo** da pasta (não a pasta) e compacte. `tests/`, `README.md` e `.env.example` não precisam ir.
2. Em <https://discloud.com>, entre com o Discord e use **Adicionar bot / Upload** para enviar o `bot.zip` (ou o comando de upload do servidor oficial da Discloud).
3. Acompanhe os **logs** do painel até aparecer `✅ Online como …` e `comando(s) sincronizado(s)`.
4. Se a Discloud avisar falta de memória, aumente `RAM` no `discloud.config` (ex.: `RAM=150`) e reenvie.

### 7) Teste ponta a ponta (faça antes de divulgar)
1. `/testar-pix` → cole o código no app do banco e confira **nome do recebedor e valor** (não precisa pagar).
2. `/comprar` → abra o item **Template de Teste (R$ 1,00)** → **🛒 Comprar**.
3. Entre no canal privado criado, confira o Pix e o QR Code, toque em **📋 Copiar Pix**.
4. (Pague R$ 1,00 de verdade uma vez para validar a conta recebedora.) Toque em **✅ Já paguei**.
5. Como equipe: `/pedidos` → **✅ Confirmar Pagamento** → a entrega aparece no canal.
6. `/dashboard` → a venda deve aparecer em 24h/7d/30d/total.
7. `/fechar-pedido` → arquive o canal. Depois **desative** o item de teste com `/toggle-template`.

---

## 🎨 Personalização White-Label
Tudo no `.env` — sem mexer em código:

| Variável | Efeito |
|---|---|
| `BRAND_NAME` | Nome nos embeds, `/dashboard` e status do bot |
| `BRAND_FOOTER` | Rodapé de todos os embeds |
| `BRAND_COLOR_HEX` | Cor principal |
| `BRAND_LOGO_URL` / `BRAND_BANNER_URL` | Opcionais. Vazios = embeds sem foto (padrão) |
| `BRAND_SUPPORT_TEXT` | Texto de orientação no canal do pedido |
| `PIX_KEY`, `PIX_RECEIVER_NAME`, `PIX_RECEIVER_CITY`, `PIX_TXID_PREFIX` | Dados do recebedor |
| `ADMIN_ROLE_NAME` / `ADMIN_ROLE_ID` | Quem é equipe |
| `ORDERS_CATEGORY_ID`, `LOGS_CHANNEL_ID` | Onde criar pedidos e enviar logs |

Para revender: duplique o projeto, troque o `.env` e crie um projeto Supabase por cliente.

### Produtos com chave de licença
1. `/adicionar-template` com `requer_chave: True` (ou `/editar-template`).
2. `/adicionar-chaves` → cole as chaves, uma por linha.
3. A cada pagamento confirmado, **1 chave livre** é reservada de forma atômica e entregue no canal. Sem estoque, a confirmação é bloqueada com aviso.

---

## 🧯 Troubleshooting

| Sintoma | Causa provável / solução |
|---|---|
| Console: `Configuração inválida…` | O bot lista cada variável faltando/errada. Corrija o `.env`. |
| `Não consegui acessar o Supabase` | URL/chave erradas **ou** o `schema.sql` não foi executado. Use a chave **service_role**. |
| `DISCORD_TOKEN inválido` | Gere outro em *Bot → Reset Token* e atualize o `.env`. |
| Comandos não aparecem | Preencha `GUILD_ID` (instantâneo) ou aguarde alguns minutos; confirme o scope `applications.commands`. |
| “Não consegui criar seu canal privado” | Dê **Gerenciar Canais** ao bot e acesso à categoria `ORDERS_CATEGORY_ID`; cargo do bot acima do cargo da equipe. |
| Cliente vê erro ao pagar no banco | Rode `/testar-pix`; confira `PIX_KEY` (CPF/CNPJ só números, telefone `+55…`). |
| “Apenas a equipe…” | Seu cargo deve ter o nome de `ADMIN_ROLE_NAME` (ou ID em `ADMIN_ROLE_ID`), ou a permissão Administrador. |
| Confirmou, mas “entrega falhou” | O canal foi apagado ou o bot perdeu permissão. Corrija e use **🔁 Reenviar entrega**. |
| QR Code não aparece | A lib `segno` não instalou; o Pix Copia e Cola funciona normalmente. |
| Bot reinicia/cai na Discloud | Veja os logs; aumente `RAM` no `discloud.config`. |

## 🔐 Segurança
- Nunca publique `.env`, token do bot ou `service_role`. Se vazar: *Reset Token* e *Reset API keys*.
- Dê o cargo da equipe só a quem é de confiança: ele aprova pagamentos.
- Confirme pagamentos **olhando o extrato do banco**, não apenas o comprovante em imagem (comprovantes podem ser falsificados).
- Este bot confirma pagamento **manualmente** (como no tutorial). Para confirmação 100% automática seria preciso integrar um PSP/API de Pix com webhook (Mercado Pago, Efí, etc.).
#   b o t - d e - v e n d a s - p i x  
 