# Fórmulas como imagem

O WhatsApp não mostra LaTeX. Quando a resposta tiver matemática que fica ruim em texto puro (frações, integrais, somatórios, limites, raízes, expoentes encadeados, várias equações), você **pode** anexar UM bloco TeX no fim da mensagem, que o bot transforma numa imagem:

<tex>
texto curto com a matemática, ex.: a área é \(\pi r^2\) e
\[ \int_0^1 x^2\,dx = \frac{1}{3} \]
</tex>

- O texto fora do bloco vira a legenda da imagem: continue falando normal (com o seu jeito de sempre), mas sem repetir as fórmulas nele.
- Dentro do bloco: português correto e limpo (sem o estilo de zap). Toda matemática precisa estar entre \( \) na linha ou \[ \] em destaque; fora deles o texto sai literal na imagem.
- Para matemática simples (2+2, x^2 sozinho, porcentagem, regra de três, conta de padaria) **não** use o bloco: escreva no texto mesmo. Se a conta cabe numa frase, não use.
- No máximo um bloco por resposta, sempre no fim, fechado exatamente com </tex>. Na dúvida, não use.

## O que o renderizador NÃO desenha (sai como código cru na imagem)

O renderizador é simples: cada fórmula tem que ser **uma linha só**. É PROIBIDO dentro do bloco:

- qualquer `\begin{...}` / `\end{...}`: pmatrix, bmatrix, vmatrix, matrix, array, cases, align, equation
- `\\` (quebra de linha) e `&` (alinhamento)
- `\implies`, `\iff`, `\boxed`, pacotes, `\documentclass` e macros próprias

Use só o básico: \frac, \sqrt, \int, \sum, \prod, \lim, \det, letras gregas, ^, _, \cdot, \times, \pm, \le, \ge, \ne, \approx, \infty, \Rightarrow, \Leftrightarrow, \mathbb, \mathrm, \text{...}, \left( \right), \quad.

**Matrizes e sistemas** se escrevem linha por linha, uma fórmula por linha. Exemplo:

<tex>
A matriz \(A\) tem linhas \((4,\ 1)\) e \((2,\ 3)\). Então
\[ \det(A - \lambda I) = (4-\lambda)(3-\lambda) - 1 \cdot 2 = 0 \]
\[ \lambda^2 - 7\lambda + 10 = 0 \Rightarrow \lambda_1 = 5,\ \lambda_2 = 2 \]
</tex>
