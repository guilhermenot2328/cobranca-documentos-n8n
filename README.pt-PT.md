# Pedidos de faturas em falta com IA, aprovação humana e leitura de documentos (n8n)

[English](README.md) · n8n · Python (FastAPI) · SQLite · LLM (compatível com OpenAI)

Projeto de demonstração para gabinetes de contabilidade. A conciliação bancária deixa sempre
pagamentos sem fatura. Este projeto transforma essa lista num processo curto e seguro:

1. **o n8n redige** um e-mail curto e cordial por pagamento (ao fornecedor, se for conhecido; senão, ao cliente);
2. **uma pessoa aprova** cada e-mail numa fila e pode corrigi-lo antes. **Nada é enviado sem aprovação**;
3. o n8n envia os aprovados pelo Gmail e acompanha as respostas;
4. o anexo (**PDF ou fotografia tirada com o telemóvel**) é lido por um modelo de linguagem para campos estruturados;
5. **o código, e não o modelo, verifica** o que foi lido (dígito de controlo do NIF, fatura emitida ao NIF certo,
   base + IVA = total, ATCUD, data) e pontua a correspondência com o pagamento;
6. o contabilista confirma e o pedido fica fechado. Cada passo fica num **registo de auditoria**.

Liga-se ao [projeto de conciliação](../conciliador-extratos): os "pagamentos sem fatura" de lá são a entrada deste.

> Todos os dados deste repositório são fictícios (empresas, pessoas, NIF, e-mails com `.example`).

![Documentos recebidos à espera de confirmação](docs/screenshots/02-documentos-recebidos.png)

## Arquitetura

```mermaid
flowchart LR
    R[Conciliação<br/>pagamentos sem fatura] --> W1
    subgraph n8n
      W1[1 · Pedir documentos<br/>o modelo redige o e-mail]
      W2[2 · Enviar aprovados<br/>Gmail]
      W3[3 · Ler respostas<br/>texto do PDF / modelo de visão]
    end
    W1 -- POST /api/requests --> D[(docbridge<br/>FastAPI + SQLite)]
    D -- fila de aprovação --> H((Contabilista))
    H -- aprovar / corrigir / recusar --> D
    D -- só os aprovados --> W2
    W2 -- threadId --> D
    W3 -- campos lidos --> D
    D -- verificações + pontuação --> H
```

**Porquê esta divisão.** O n8n faz o que faz bem: agendamentos, Gmail, chamadas ao modelo, ficheiros.
As regras que nunca podem falhar (só sai o que foi aprovado, um pedido por movimento, verificar o que o
modelo leu) estão num pequeno serviço Python com testes, para não dependerem de alguém editar um fluxo
mais tarde. A API recusa marcar como enviado um pedido que ninguém aprovou (HTTP 409).

## Os três fluxos

| Fluxo | Arranque | O que faz |
|---|---|---|
| [`01-pedir-documentos.json`](workflows/01-pedir-documentos.json) | dias úteis às 8h | Lê os pagamentos sem fatura → o modelo redige assunto e texto em português de Portugal (se a resposta não for JSON válido, usa um modelo de texto) → põe na fila de aprovação. **Não envia nada.** |
| [`02-enviar-aprovados.json`](workflows/02-enviar-aprovados.json) | a cada 15 min | Lê **só os pedidos aprovados** → Gmail → regista o `threadId` para associar as respostas. |
| [`03-ler-respostas.json`](workflows/03-ler-respostas.json) | Gmail, novo e-mail com anexo | Ignora conversas que não iniciou → um item por PDF/imagem → PDF: texto + modelo; fotografia: modelo de visão → envia os campos ao docbridge, que verifica e propõe. |

![Fluxo 3 no n8n](docs/screenshots/06-n8n-fluxo-3.png)

Para usar: no n8n, *Workflows → Import from file*; no nó *Configuração*, preencher `api_url` e `api_token`;
adicionar as credenciais do Gmail e da OpenAI.

## Experimentar em dois minutos (sem contas nem chaves)

```bash
pip install -r requirements.txt
python demo.py        # o ciclo completo, pela mesma API que os fluxos usam
make queue            # http://localhost:8000
```

Resultado com os dados de exemplo:

- 4 pagamentos sem fatura → 4 e-mails na fila;
- o contabilista aprova 3 e recusa 1 (a fatura da gráfica já existe, a diferença é de 9 €);
- tentar enviar o recusado → HTTP 409;
- respostas: PDF da canalização com pontuação 100 e sem alertas; PDF da Frio Total com alerta
  **emitida ao NIF pessoal**; fotografia do talão da Bytefix com alerta **leitura incerta do ATCUD**.

![Fila de aprovação](docs/screenshots/01-fila-de-aprovacao.png)

## Como foi testado

- **Regras e API**: 20 testes `pytest` (aprovação obrigatória, sem envio duplicado, envia-se o texto corrigido,
  conversas desconhecidas ignoradas, verificações de NIF, totais, ATCUD e data, pontuação, token).
- **Os fluxos n8n**: [`scripts/check_workflows_in_n8n.py`](scripts/check_workflows_in_n8n.py) importa os três
  ficheiros para **um n8n real (2.x)** e corre-os contra o docbridge. Reais: todos os nós, expressões, chamadas
  HTTP, extração de PDF, cadeia do modelo e nó de visão. Substituídos: o Gmail (um nó Code com a mesma saída) e a
  OpenAI ([`scripts/fake_openai.py`](scripts/fake_openai.py), um substituto local que regista os prompts recebidos).
  Resultado: 4 pedidos redigidos pelo nó do modelo, 3 enviados, o recusado não, 3 documentos propostos.

**Não testado com um modelo real nem com uma caixa de correio real.** A fotografia da demo é lida a partir de uma
resposta de exemplo do modelo ([`samples/model_outputs/`](samples/model_outputs)); com uma chave real, o mesmo código
envia a imagem ao modelo. A precisão em talões reais tem de ser medida com documentos do próprio gabinete.

## RGPD e alojamento

- Só sai o necessário: o movimento (data, valor, descrição) e o anexo.
- O endereço do modelo é configurável (`LLM_BASE_URL`): um serviço alojado na UE e compatível com OpenAI, com
  acordo de tratamento de dados, ou um modelo alojado pelo próprio gabinete. O n8n e o docbridge podem correr num
  servidor na UE.
- Cada rascunho, aprovação, correção, envio e decisão fica registado com quem e quando.
- Sem dados reais, chaves ou credenciais neste repositório.

Licença MIT.
