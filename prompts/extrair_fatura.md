Extrai os dados deste documento fiscal português (fatura, fatura-recibo, fatura simplificada ou recibo).

Responde só com JSON, sem texto à volta, com estes campos:
{
  "tipo_documento": "fatura | fatura-recibo | fatura simplificada | recibo | outro",
  "numero": "número do documento, ex. FT A/123",
  "atcud": "código ATCUD, se existir",
  "data_emissao": "AAAA-MM-DD",
  "fornecedor_nome": "...",
  "fornecedor_nif": "9 dígitos",
  "cliente_nif": "9 dígitos ou null",
  "total_sem_iva": 0.00,
  "iva": 0.00,
  "total": 0.00,
  "moeda": "EUR",
  "descricao_curta": "o que foi comprado, em até 8 palavras",
  "confianca": 0.0,
  "campos_incertos": ["nomes dos campos que não conseguiste ler com certeza"]
}

Regras:
- Nunca adivinhes. Se um campo não estiver legível, usa null e junta o nome a "campos_incertos".
- Valores com ponto decimal (184.50), sem símbolo de moeda.
- "confianca" de 0 a 1: a tua certeza global na leitura.
