-- =====================================================================
--  White-Label Discord Store Bot v2  •  Schema do Supabase (PostgreSQL)
--  Idempotente: pode ser executado várias vezes sem apagar dados.
--  Como usar: Supabase > SQL Editor > New query > cole tudo > Run.
-- =====================================================================

-- ---------------------------------------------------------------------
-- 1) PRODUTOS (templates / sistemas White-Label)
-- ---------------------------------------------------------------------
create table if not exists public.products (
    id                    uuid primary key default gen_random_uuid(),
    name                  text        not null,
    description           text        not null default '',
    price                 numeric(12,2) not null check (price > 0),
    version               text        not null default '1.0.0',
    license_type          text        not null default 'White-Label',
    image_url             text,
    delivery_url          text,
    delivery_instructions text,
    requires_key          boolean     not null default false,
    is_active             boolean     not null default true,
    sort_order            integer     not null default 0,
    created_at            timestamptz not null default now(),
    updated_at            timestamptz not null default now()
);

create index if not exists idx_products_active_sort
    on public.products (is_active, sort_order, created_at);

-- ---------------------------------------------------------------------
-- 2) PEDIDOS
--    status:          pending | paid | cancelled
--    delivery_status: pending | delivered | failed
--    (product_id vira NULL se o produto for apagado: o histórico é preservado)
-- ---------------------------------------------------------------------
create table if not exists public.orders (
    id                uuid primary key default gen_random_uuid(),
    order_number      bigserial   not null unique,
    guild_id          text        not null,
    user_id           text        not null,
    user_name         text,
    product_id        uuid references public.products (id) on delete set null,
    product_name      text        not null,
    amount            numeric(12,2) not null check (amount > 0),
    status            text        not null default 'pending'
                                  check (status in ('pending', 'paid', 'cancelled')),
    channel_id        text,
    txid              text,
    pix_payload       text,
    delivery_status   text        not null default 'pending'
                                  check (delivery_status in ('pending', 'delivered', 'failed')),
    delivered_at      timestamptz,
    delivery_error    text,
    confirmed_by      text,
    confirmed_by_name text,
    paid_at           timestamptz,
    cancelled_at      timestamptz,
    cancelled_by      text,
    cancel_reason     text,
    closed_at         timestamptz,
    created_at        timestamptz not null default now(),
    updated_at        timestamptz not null default now()
);

create index if not exists idx_orders_status_created on public.orders (status, created_at desc);
create index if not exists idx_orders_user_status    on public.orders (user_id, status);
create index if not exists idx_orders_channel        on public.orders (channel_id);
create index if not exists idx_orders_paid_at        on public.orders (paid_at desc) where status = 'paid';

-- ---------------------------------------------------------------------
-- 3) CHAVES / LICENÇAS DE ENTREGA (opcional, 1 chave por pedido)
-- ---------------------------------------------------------------------
create table if not exists public.delivery_keys (
    id               uuid primary key default gen_random_uuid(),
    product_id       uuid not null references public.products (id) on delete cascade,
    key_value        text not null,
    is_used          boolean     not null default false,
    used_by_order_id uuid references public.orders (id) on delete set null,
    used_at          timestamptz,
    created_at       timestamptz not null default now(),
    unique (product_id, key_value)
);

create index if not exists idx_delivery_keys_free
    on public.delivery_keys (product_id, created_at) where is_used = false;

-- ---------------------------------------------------------------------
-- 4) LOG DE EVENTOS (auditoria)
-- ---------------------------------------------------------------------
create table if not exists public.event_logs (
    id         bigserial primary key,
    event_type text not null,
    message    text not null,
    order_id   uuid references public.orders (id) on delete set null,
    metadata   jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create index if not exists idx_event_logs_created on public.event_logs (created_at desc);
create index if not exists idx_event_logs_order   on public.event_logs (order_id);

-- ---------------------------------------------------------------------
-- 5) SEGURANÇA: RLS ligado, sem policies públicas.
--    Somente a chave service_role (usada pelo bot) consegue ler/escrever.
--    NUNCA exponha a service_role em sites ou repositórios públicos.
-- ---------------------------------------------------------------------
alter table public.products      enable row level security;
alter table public.orders        enable row level security;
alter table public.delivery_keys enable row level security;
alter table public.event_logs    enable row level security;

-- ---------------------------------------------------------------------
-- 6) DADOS DE EXEMPLO (só entram se ainda não existirem, comparando o nome)
--    SÓ o item de teste (R$ 1,00) entra ATIVO. Os demais entram DESATIVADOS porque os links de entrega
--    abaixo são fictícios: troque o link com /editar-template e ligue com /toggle-template quando estiver pronto.
-- ---------------------------------------------------------------------
insert into public.products
    (name, description, price, version, license_type, image_url, delivery_url,
     delivery_instructions, requires_key, is_active, sort_order)
select v.name, v.description, v.price, v.version, v.license_type, v.image_url, v.delivery_url,
       v.delivery_instructions, v.requires_key, (v.sort_order = 0), v.sort_order
from (values
    ('Template de Teste (R$ 1,00)',
     'Produto para testar o fluxo completo: compra, Pix, confirmação e entrega. Desative depois com /toggle-template.',
     1.00::numeric, '1.0.0', 'Teste', null::text,
     'https://example.com/entrega/teste',
     'Este é um produto de teste. Nenhum arquivo real será entregue.', false, 0),
    ('Bot de Vendas Pix White-Label',
     'Sistema completo de vendas com Pix, canais privados, entrega automática e painel financeiro. Pronto para revender com a sua marca.',
     149.90::numeric, '2.1.0', 'White-Label (revenda liberada)', null::text,
     'https://example.com/entrega/bot-vendas',
     'Baixe o pacote, configure o .env e siga o README incluído.', false, 1),
    ('Sistema de Tickets Premium',
     'Atendimento por tickets com categorias, transcrições, avaliação e painel administrativo. Código-fonte completo.',
     50.00::numeric, '1.4.0', 'Uso comercial (1 servidor)', null::text,
     'https://example.com/entrega/tickets',
     'Siga o guia de instalação no link de entrega.', false, 2),
    ('Pacote Servidor Completo (Template)',
     'Template de servidor Discord pronto: categorias, canais, cargos, regras e automações. Basta duplicar e personalizar.',
     39.90::numeric, '3.0.0', 'Template Discord', null::text,
     'https://discord.new/exemplo',
     'Abra o link, crie seu servidor a partir do template e ajuste os cargos.', false, 3),
    ('Licença Mensal - Bot Moderação Pro',
     'Bot de moderação com anti-raid, logs avançados e automod. A licença é enviada como chave única.',
     29.90::numeric, '1.0.0', 'Licença por chave (30 dias)', null::text,
     'https://example.com/ativar',
     'Ative sua licença usando a chave abaixo no link de ativação.', true, 4)
) as v(name, description, price, version, license_type, image_url, delivery_url,
       delivery_instructions, requires_key, sort_order)
where not exists (select 1 from public.products p where p.name = v.name);


-- =====================================================================
--  VERSÃO 2: pagamento automático, cupons, avaliações e proteção
--  (também idempotente; serve para instalar do zero ou atualizar o banco da v1)
-- =====================================================================

-- 7) Novos campos nos pedidos
alter table public.orders add column if not exists payment_provider text not null default 'manual';
alter table public.orders add column if not exists mp_payment_id    text;
alter table public.orders add column if not exists original_amount  numeric(12,2);
alter table public.orders add column if not exists discount         numeric(12,2) not null default 0;
alter table public.orders add column if not exists coupon_code      text;
alter table public.orders add column if not exists late_alerted_at  timestamptz;

create index if not exists idx_orders_provider_status on public.orders (payment_provider, status);
create index if not exists idx_orders_user_created    on public.orders (user_id, created_at desc);

-- 8) Cupons de desconto
create table if not exists public.coupons (
    id         uuid primary key default gen_random_uuid(),
    code       text not null unique,
    kind       text not null check (kind in ('percent', 'fixed')),
    value      numeric(12,2) not null check (value > 0),
    max_uses   integer check (max_uses is null or max_uses > 0),
    used_count integer not null default 0 check (used_count >= 0),
    expires_at timestamptz,
    product_id uuid references public.products (id) on delete cascade,
    is_active  boolean not null default true,
    created_at timestamptz not null default now()
);

-- 9) Avaliações dos clientes (1 por pedido)
create table if not exists public.reviews (
    id         uuid primary key default gen_random_uuid(),
    order_id   uuid not null unique references public.orders (id) on delete cascade,
    product_id uuid references public.products (id) on delete set null,
    user_id    text not null,
    rating     integer not null check (rating between 1 and 5),
    comment    text,
    created_at timestamptz not null default now()
);

create index if not exists idx_reviews_created on public.reviews (created_at desc);

alter table public.coupons enable row level security;
alter table public.reviews enable row level security;
