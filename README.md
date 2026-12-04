# ⚽ WM_Imports API - Backend RESTful (Python / FastAPI)

![Python](https://img.shields.io/badge/Python-3.13+-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-15.x-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)
![Status](https://img.shields.io/badge/Status-Em_Desenvolvimento_(Sprint_2)-yellow?style=for-the-badge)

API RESTful desenvolvida em **Python** e **FastAPI** para a sustentação da plataforma de e-commerce **WM_Imports**, especializada na comercialização de camisas de futebol (Seleções, Clubes Nacionais e Internacionais). Projeto de Extensão Universitária com entrega final agendada para **07/12/2026**.

---

## 📌 Visão Geral da API

A **WM_Imports API** provê todos os serviços e regras de negócio essenciais para o funcionamento do e-commerce. A aplicação é responsável por gerenciar o catálogo de camisas, controlar o estoque relacional por tamanhos (P, M, G, GG), autenticar usuários e administradores com segurança, calcular fretes em tempo real, processar pagamentos assíncronos via Webhooks do Mercado Pago e enviar notificações operacionais.

---

## 🚀 Funcionalidades Principais (Backend)

* **🔐 Autenticação & Segurança (JWT / RBAC):** Criptografia de senhas com `bcrypt`, geração de Tokens JWT e controle de permissões por perfil (*Cliente* vs. *Administrador*).
* **📦 Gestão de Produtos e Estoque:** CRUD relacional no PostgreSQL com controle por tamanho (P, M, G, GG) e categorias (Seleções, Nacionais e Internacionais).
* **🚚 Integração de Frete:** Integração com a API do **ViaCEP** para autocompletar endereços e cálculo dinâmico de envio (Normal e Expressa).
* **💳 Gateway de Pagamento & Webhooks:** Comunicação assíncrona com Mercado Pago para geração de QR Code PIX/Cartão e atualização automática de status do pedido.
* **⚡ Upload de Mídias na Nuvem:** Envio e otimização de imagens de produtos e banners diretamente para Cloud Storage (Supabase Storage/Cloudinary).
* **📄 Documentação Interativa:** Interfaces Swagger UI (`/docs`) e ReDoc (`/redoc`) geradas nativamente pelo FastAPI.

---

## 🛠️ Tecnologias e Bibliotecas

* **Linguagem:** Python 3.13+
* **Framework Web:** [FastAPI](https://fastapi.tiangolo.com/)
* **Servidor ASGI:** [Uvicorn](https://www.uvicorn.org/)
* **Validação de Dados:** Pydantic v2
* **Banco de Dados:** PostgreSQL (SQLAlchemy ORM / Alembic para migrations)
* **Variáveis de Ambiente:** `python-dotenv`
* **Criptografia e Autenticação:** `passlib`, `bcrypt`, `python-jose` (JWT)

---

## 📂 Estrutura do Projeto

```text
WM_imports_api/
├── app/
│   ├── api/            # Endpoints e roteadores da API (v1)
│   ├── core/           # Configurações globais, segurança (JWT) e variáveis
│   ├── db/             # Conexão com banco PostgreSQL e modelos SQLAlchemy
│   ├── schemas/        # Schemas Pydantic de validação de dados
│   └── services/       # Regras de negócio e integrações externas (ViaCEP, Mercado Pago)
├── .env.example        # Modelo de configuração de variáveis de ambiente
├── .gitignore          # Arquivos ignorados pelo Git
├── main.py             # Ponto de entrada da aplicação FastAPI
├── requirements.txt    # Lista de dependências Python
└── README.md           # Documentação técnica do backend


⚙️ Como Executar a API Localmente
Pré-requisitos
 °  Python 3.13+ instalado no sistema.

 °  Gerenciador de pacotes pip.

 °  Banco de dados PostgreSQL instalado localmente ou instância no Supabase.

Passo a Passo
    1.  Clone o repositório:
        Bash
        git clone [https://github.com/samuelvaleriano/WM_imports_api.git](https://github.com/          samuelvaleriano/WM_imports_api.git)
        cd WM_imports_api

    2.  Crie e ative o Ambiente Virtual (.venv):
        °   Cmder / CMD:

            DOS
            .\.venv\Scripts\activate

        °   Windows PowerShell:

            PowerShell
            .\.venv\Scripts\Activate.ps1
        
        °   Linux / macOS / Git Bash:

            Bash
            source .venv/bin/activate

    3.  Instale as dependências do projeto:
        Bash
        pip install -r requirements.txt
    
    4.  Configure as Variáveis de Ambiente:
        Crie um arquivo .env na raiz do projeto com a seguinte estrutura:

        Snippet de código

        PORT=8000
        DATABASE_URL=postgresql://usuario:senha@localhost:5432/wmimports_db
        SECRET_KEY=sua_chave_secreta_jwt_aqui
        ALGORITHM=HS256
        ACCESS_TOKEN_EXPIRE_MINUTES=1440
        MP_ACCESS_TOKEN=TEST-seu_access_token_de_teste

    5.  Execute a aplicação (Uvicorn):
        Bash
        uvicorn app.main:app --reload
    
    6.  Acesse a Documentação da API:
        °   Swagger UI: http://127.0.0.1:8000/docs
        °   ReDoc: http://127.0.0.1:8000/redoc

### Deploy no Render e frontend na Vercel

O arquivo `render.yaml` configura o serviço web, os comandos de instalação e
inicialização e o healthcheck em `GET /health`. Configure no Render
`DATABASE_URL`, `SECRET_KEY`, `FRONTEND_URL`, `PUBLIC_BASE_URL`,
`RESEND_API_KEY`, `SUPABASE_URL` e `SUPABASE_SERVICE_ROLE_KEY`. `CORS_ORIGINS`
é opcional e aceita origens separadas por vírgula; subdomínios `vercel.app` e
localhost de desenvolvimento já são aceitos.

Fotos de perfil vão para Supabase Storage quando URL e chave de serviço estão
configuradas. `SUPABASE_STORAGE_BUCKET` é opcional e usa `uploads` como padrão.
Sem credenciais do Supabase, a API salva localmente em `/uploads/`, o que serve
para desenvolvimento mas não persiste após reinicializações do Render.
`PUBLIC_BASE_URL` deve ser a URL pública do backend e é usada para URLs públicas
de imagens; `FRONTEND_URL` é a URL do frontend e recebe links de redefinição de
senha.

### Perfil do cliente e histórico de pedidos

As rotas abaixo exigem `Authorization: Bearer <access_token>`. Login e
`GET /api/v1/auth/me` (também disponível em `/api/v1/usuarios/me`) retornam
`id`, `nome`, `email`, `role`, `perfil` e `avatar_url`.

```text
PATCH /api/v1/usuarios/me
POST  /api/v1/usuarios/me/avatar
POST  /api/v1/usuarios/me/alterar-senha
GET   /api/v1/pedidos/meus
```

O upload do perfil recebe o campo multipart `file`, aceita JPEG, PNG, WEBP,
HEIC, HEIF e AVIF (incluindo `application/octet-stream` com extensão reconhecida)
com até 15 MB. As imagens são corrigidas pela orientação EXIF, redimensionadas
para até 512 × 512 pixels e convertidas para WEBP antes de serem salvas em
`/uploads/avatars/` ou no Supabase Storage. O histórico contém os pedidos do
usuário autenticado e contadores por estado do pedido e da entrega.

A recuperação usa `POST /api/v1/auth/recuperar-senha` com `{"email": "..."}`;
o link enviado expira em 15 minutos e o formulário frontend deve enviar
`{"token": "...", "nova_senha": "..."}` para
`POST /api/v1/auth/reset-password`. Configure `RESEND_API_KEY` e
`FRONTEND_URL` para habilitar o envio; sem `FRONTEND_URL`, é usada
`PUBLIC_BASE_URL` ou `http://localhost:5173`. A assinatura usa
`PASSWORD_RESET_SECRET` quando definida e, caso contrário, `SECRET_KEY`
(também usada para os tokens JWT de acesso).

### Pagamentos com Mercado Pago

Instale as dependências com `pip install -r requirements.txt` e configure
`MP_ENVIRONMENT=test` e `MP_ACCESS_TOKEN` no `.env` do backend usando o Access
Token de teste do vendedor durante o desenvolvimento. O token pode começar
com `TEST-` ou `APP_USR-`; confirme que o seletor do painel do Mercado Pago está
em **Teste** antes de copiar a credencial. Como `APP_USR-` também pode identificar
credenciais de produção, o prefixo sozinho não permite distinguir os ambientes.
Para produção, defina `MP_ENVIRONMENT=production` junto do Access Token de
produção.
Nunca envie o token ao frontend nem o adicione ao Git. O `.env.example` contém
apenas valores ilustrativos.

Os endpoints exigem autenticação Bearer. O frontend deve tokenizar o cartão
com o SDK oficial do Mercado Pago e enviar somente o token gerado; não envie
número do cartão nem código de segurança para esta API.
O backend integra com a Orders API (`POST /v1/orders`) e consulta o status
pela order criada (`GET /v1/orders/{id}`).

```text
POST /api/v1/frete/calcular
GET  /api/v1/frete?cep=01001-000&subtotal=100
POST /api/v1/pagamentos/pix
POST /api/v1/pagamentos/cartao
GET  /api/v1/pagamentos/{payment_id}/status
```

O `POST /api/v1/frete/calcular` aceita `cep`, `subtotal` e
`quantidade_itens` (opcional, padrão `1`), normaliza o CEP e responde com
`{"cep": "...", "opcoes": [...]}`. As opções `pac` (Econômico (PAC)) e
`sedex` (Expresso (SEDEX)) incluem prazo e valor estimados por faixa postal.
Não há credenciais ou integração de transportadora configuradas neste backend;
por isso a rota usa a tabela de fallback. Configure opcionalmente
`FRETE_GRATIS_MINIMO` para habilitar frete grátis a partir de um subtotal.

Exemplo de criação de PIX:

```json
{
  "itens": [{"variacao_id": 1, "quantidade": 1}],
  "nome": "Ana da Silva",
  "cpf": "529.982.247-25",
  "cep": "01001-000",
  "frete_opcao": "pac",
  "modalidade_frete": "PAC",
  "prazo_entrega_dias": 7,
  "subtotal": 20.00,
  "valor_frete": 18.90,
  "valor_total": 38.90
}
```

Para cartão, envie os mesmos campos e também `token`, `installments` e
`payment_method_id`. O total declarado pode ser enviado em `valor_total` ou,
para compatibilidade, em `total` ou `amount`. A API sempre calcula subtotal e
total usando os preços e descontos atuais do banco; valores enviados são
checados e divergências exigem atualizar o carrinho.
O backend recalcula o frete para a opção selecionada e soma o valor ao subtotal
antes de enviar a cobrança. `frete_opcao` é compatível com o campo legado
`frete_id`; se enviar `valor_frete`, ele é conferido contra o valor recalculado.
`modalidade_frete` e `prazo_entrega_dias` são opcionais e ficam registrados no
pedido. Quando o pagamento é aprovado, o backend grava a data UTC e calcula a
data limite de entrega para prazos maiores que zero.
O campo `nome` do checkout é normalizado e usado como nome do pagador quando
enviado; se omitido, a API usa o nome cadastrado no perfil, que deve conter
nome e sobrenome.
O PIX retorna `pedido_id`, `qr_code`, `pix_copia_cola` e `qr_code_base64`, além
dos campos `pix_qr_code` e `pix_qr_code_base64` mantidos para compatibilidade.
O cartão retorna `pedido_id`, `status` e `mensagem`; recusas e erros de validação
retornam HTTP 400/422 com o detalhe do motivo.
O `payment_id` retornado pode ser consultado na rota de status, que só permite
acesso ao pedido do usuário autenticado. O estoque é decrementado uma única vez
quando a consulta confirma aprovação. O checkout mantém consulta ativa como
redundância; o webhook também atualiza pedidos quando o cliente sai da página.

#### Webhooks de pagamento

Configure `MP_WEBHOOK_SECRET` com a assinatura secreta da aplicação em
**Suas integrações > Webhooks > Configurar notificações**. Cadastre
`https://<seu-dominio>/api/webhooks/mercadopago` e habilite os eventos **Order**
e, se necessário para compatibilidade, **Payment**. O endpoint valida
`x-signature` e `x-request-id`, consulta o recurso com o Access Token do backend
e atualiza o pedido de forma idempotente. Não use a chave secreta no frontend.

Para desenvolvimento local, exponha o servidor com um túnel HTTPS e cadastre a
URL pública terminando em `/api/webhooks/mercadopago`. Não cadastre
`127.0.0.1` ou `localhost` no painel: o Mercado Pago não consegue acessá-los.

#### Notificações de venda por e-mail

Configure `RESEND_API_KEY`, `EMAIL_FROM` e `LOJISTA_EMAIL` no ambiente do
backend. Quando o pagamento for aprovado pela primeira vez, o webhook agenda
uma confirmação para o cliente e um alerta operacional para o lojista. Sem
`RESEND_API_KEY`, os e-mails são ignorados com aviso no log e o webhook continua
respondendo normalmente.

O checkout aceita `endereco_entrega` como texto opcional em PIX ou cartão; envie
o endereço completo ou `Retirada`. Esse valor é guardado no pedido e exibido
nas notificações.

### Login padrão do lojista (desenvolvimento)

Na inicialização, o backend cria o administrador caso ele ainda não exista:

```text
E-mail: admin@wmimports.com
Senha: Admin@123456
Perfil: admin
```

O cadastro é idempotente: reiniciar a API não duplica o usuário. Para alterar as
credenciais, defina `ADMIN_EMAIL`, `ADMIN_PASSWORD` e `ADMIN_NAME` no arquivo
`.env` antes de iniciar o backend. Em produção, use uma senha diferente.

### Upload de imagens e cadastro de produtos

Configure no `.env` as credenciais do Supabase Storage:

```text
SUPABASE_URL=https://seu-projeto.supabase.co
SUPABASE_SERVICE_ROLE_KEY=...
SUPABASE_STORAGE_BUCKET=product-images
```

Crie no Supabase um bucket público chamado `product-images` (ou use o nome
definido em `SUPABASE_STORAGE_BUCKET`). Os uploads de produto aceitam JPEG, PNG,
WEBP, HEIC, HEIF e AVIF (incluindo `application/octet-stream` com extensão
reconhecida), até 15 MB por arquivo, e são redimensionados e convertidos para
WEBP antes do envio:

```text
POST /api/v1/admin/upload
POST /api/admin/upload
```

Para cadastrar produto com vários arquivos, envie `multipart/form-data` para
`POST /api/v1/produtos/` com `dados` como JSON e repita o campo `imagens` para
cada arquivo (até 8 imagens, 15 MB cada). Fotos de perfil aceitam os mesmos
formatos e limite, são convertidas para WEBP e redimensionadas para no máximo
512 × 512 pixels. A edição continua aceitando JSON e pode atualizar a lista pelo
campo `imagens`:

```text
POST  /api/v1/produtos/
PATCH /api/v1/produtos/{produto_id}
```

O cadastro também aceita o formato JSON legado. Os nomes de categoria
`Masculino`, `Feminino`, `Retrô`, `Infantil`, `Seleções` e `Lançamentos` são
mantidos como strings e seus slugs são normalizados sem acentos. Produtos
continuam associados à categoria por meio da hierarquia de time existente.

Exemplo de JSON no campo `dados` (ou como corpo JSON legado):

```json
{
  "nome": "Camisa Flamengo",
  "preco": 349.9,
  "imagem_url": "https://seu-projeto.supabase.co/storage/v1/object/public/product-images/products/arquivo.webp",
  "imagens": [
    "https://seu-projeto.supabase.co/storage/v1/object/public/product-images/products/arquivo.webp",
    "https://seu-projeto.supabase.co/storage/v1/object/public/product-images/products/costas.webp",
    "https://seu-projeto.supabase.co/storage/v1/object/public/product-images/products/detalhe.webp"
  ],
  "imagens_galeria": [
    "https://seu-projeto.supabase.co/storage/v1/object/public/product-images/products/costas.webp",
    "https://seu-projeto.supabase.co/storage/v1/object/public/product-images/products/detalhe.webp"
  ],
  "modelo_3d_url": "https://seu-projeto.supabase.co/storage/v1/object/public/product-images/products/camisa.glb",
  "time_id": 1,
  "descricao": "Camisa oficial",
  "ativo": true,
  "variacoes": [
    {"tamanho": "M", "estoque": 10},
    {"tamanho": "G", "estoque": 5}
  ]
}
```

URLs de upload são guardadas na ordem enviada; a primeira é sincronizada com
`imagem_url` e `imagem_capa`. A API aceita `imagens` e `imagens_galeria` como
nomes compatíveis para a lista completa e os expõe sincronizados na resposta.
Produtos com itens em pedidos são desativados ao excluir para preservar o histórico. O
endpoint público `GET /api/v1/produtos/{produto_id}` retorna a galeria e todas
as variações cadastradas, inclusive tamanhos com `estoque: 0`.
O campo `estoque` do produto representa o total das variações e é sincronizado
no cadastro, edição e confirmação da venda. Quando uma venda zera o total, o
produto fica inativo por estoque e volta a ficar ativo após o estorno de uma
venda cancelada; produtos arquivados manualmente permanecem inativos.
Atualmente a grade suportada pelo backend é P, M, G e GG.

O cadastro também aceita `desconto_percentual`, com valor entre `0` e `100`.
O campo é persistido em `produtos.desconto_percentual`; `0` significa que o
produto não está em promoção. O frontend pode calcular o preço promocional com:

```text
preco_promocional = preco * (1 - desconto_percentual / 100)
```

Endpoints administrativos para preencher o formulário:

```text
GET /api/v1/admin/catalog/categories
GET /api/v1/admin/catalog/subcategories?categoria_id=1
GET /api/v1/admin/catalog/teams?subcategoria_id=1
```

Todos exigem `Authorization: Bearer <access_token>` de um usuário `admin` ou
`lojista`.

### Dashboard e gestão logística de pedidos

Os endpoints abaixo aceitam usuários `admin` e `lojista` autenticados:

```text
GET   /api/v1/admin/dashboard/resumo
GET   /api/v1/admin/dashboard/faturamento-mensal?ano=2026&mes=12
GET   /api/v1/admin/pedidos?status=pago&status_entrega=aguardando_envio&busca=Ana
PATCH /api/v1/admin/pedidos/{pedido_id}/status-entrega
POST  /api/v1/admin/pedidos/{pedido_id}/cancelar
```

O faturamento mensal usa o ano corrente quando `ano` não é informado; `mes` é
opcional e limita a resposta a um mês. A listagem aceita `status` (`pago`,
`pendente` ou `cancelado`), `status_entrega` (`aguardando_envio`, `enviado` ou
`entregue`) e busca por nome do cliente ou ID do pedido. Para atualizar a
entrega, envie `{"status_entrega":"enviado"}` e depois
`{"status_entrega":"entregue"}`. Apenas pedidos pagos podem avançar, e cada
transição registra sua data. O startup adiciona os novos campos à tabela
`pedidos` existente sem exigir uma migração manual.
O cancelamento não é permitido para pedidos já cancelados ou entregues. Em
pedidos pagos, as quantidades são devolvidas ao estoque e os avisos de
cancelamento são enviados ao cliente e ao lojista. O estorno financeiro no
provedor de pagamento não é iniciado por esta rota; o e-mail ao cliente informa
que esse estorno deve ser processado pelo meio de pagamento.

### Banner principal

O banner principal é persistido na tabela `hero_banners` e pode ser gerenciado
pelo lojista:

```text
GET   /api/v1/admin/hero-banner
PATCH /api/v1/admin/hero-banner
POST  /api/v1/admin/upload
```

O `PATCH` recebe `{ "campanhas": [...] }`. Cada campanha pode ter `id` para
atualizar uma existente ou omitir o campo para criar uma nova. Campanhas que
não vierem na lista são removidas. `imagem_url` deve ser uma URL HTTP/HTTPS
pública e `frase_promocional` não pode ser vazia. O upload retorna
`imagem_url`, aceita os formatos mobile descritos acima até 15 MB e armazena a
imagem convertida para WEBP. O `GET` sempre retorna
`{ "campanhas": [...] }`, inclusive quando a lista está vazia.

### Consulta de CEP

Use `GET /api/v1/cep/{cep}` para consultar o ViaCEP pelo backend. O CEP pode ser enviado com ou sem hífen, por exemplo:

```text
GET http://127.0.0.1:8000/api/v1/cep/01001-000
```

A resposta inclui `cep`, `logradouro`, `complemento`, `bairro`, `localidade` e `uf`. O endpoint retorna `422` para formato inválido, `404` quando o CEP não é encontrado e `502` quando o ViaCEP está indisponível ou retorna dados inválidos.

📝 Padrão de Commits (Conventional Commits)

Neste repositório utilizaremos a convenção Conventional Commits:

°   feat: Nova funcionalidade (ex: feat: adiciona rota de login com JWT)

°   fix: Correção de bug (ex: fix: ajusta validacao no schema de produto)

°   docs: Alterações em documentação (ex: docs: atualiza README com instruçoes de execução)

°   refactor: Melhoria no código sem alterar regras de negócio (ex: refactor: otimiza conexao com banco)

°   chore: Tarefas de manutenção ou dependências (ex: chore: adiciona dependencias no requirements)

📜 Licença e Contexto Acadêmico

Desenvolvido como Projeto de Extensão Universitária.

Data Limite para Entrega: 07 de Dezembro de 2026.