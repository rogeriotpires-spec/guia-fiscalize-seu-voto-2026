"""O segmentation fault de um arquivo não pode derrubar o resto da fila."""
import json
import os
import signal
import sys
import tempfile
import textwrap
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import robo


FILHO = textwrap.dedent('''
    import json, os, signal, sys, time
    for bruto in sys.stdin.buffer:
        item = bruto.decode().rstrip("\\n")
        if not item:
            break
        if item == "BOOM":
            os.kill(os.getpid(), signal.SIGSEGV)
        if item == "SLEEP":
            time.sleep(30)
        if item == "BUG":
            sys.exit(2)
        sys.stdout.buffer.write((json.dumps({"eco": item}) + "\\n").encode())
        sys.stdout.buffer.flush()
''')


class TestIsolamento(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile('w', suffix='.py', delete=False)
        self.tmp.write(FILHO)
        self.tmp.close()
        self.argv = [sys.executable, '-u', self.tmp.name]

    def tearDown(self):
        os.unlink(self.tmp.name)

    def test_segfault_no_meio_nao_perde_os_outros(self):
        # O mesmo desenho da fila presa: 20 arquivos bons e o seguinte derruba o nativo.
        itens = [f'arq-{i:02d}' for i in range(20)] + ['BOOM'] + [f'arq-{i:02d}' for i in range(20, 24)]
        saida = robo.mapear_isolado(itens, self.argv, trabalhadores=4, timeout=10)
        por_item = {}
        for item, estado, obj, codigo in saida:
            por_item[item] = (estado, obj, codigo)
        self.assertEqual(set(por_item), set(itens))
        estado, obj, codigo = por_item['BOOM']
        self.assertEqual(estado, 'falha_nativa')
        self.assertEqual(codigo, -signal.SIGSEGV)
        self.assertIsNone(obj)
        for item in itens:
            if item == 'BOOM':
                continue
            estado, obj, codigo = por_item[item]
            self.assertEqual(estado, 'ok', item)
            self.assertEqual(obj['eco'], item)

    def test_tempo_esgotado_nao_trava_a_fila(self):
        saida = robo.mapear_isolado(['SLEEP', 'depois'], self.argv, trabalhadores=1, timeout=1)
        por_item = {item: (estado, obj) for item, estado, obj, _ in saida}
        self.assertEqual(por_item['SLEEP'][0], 'tempo')
        self.assertEqual(por_item['depois'], ('ok', {'eco': 'depois'}))

    def test_saida_positiva_nao_marca_arquivo(self):
        with self.assertRaises(RuntimeError):
            robo.mapear_isolado(['BUG', 'nao-deve-gravar'], self.argv, trabalhadores=1, timeout=10)

    def test_leitores_nativos_reais_sobrevivem_a_um_segfault_vizinho(self):
        """OpenCV, zxing e MuPDF no processo filho; um SIGSEGV ao lado não os derruba."""
        nativo = textwrap.dedent('''
            import json, os, signal, sys
            sys.path.insert(0, %r)
            import numpy as np
            import robo
            img = np.full((240, 320, 3), 240, np.uint8)
            img[80:160, 100:180] = 20
            for bruto in sys.stdin.buffer:
                item = bruto.decode().rstrip("\\n")
                if not item:
                    break
                if item == "BOOM":
                    os.kill(os.getpid(), signal.SIGSEGV)
                doc = robo.fitz.open()
                pagina = doc.new_page(width=300, height=400)
                pagina.insert_text((36, 72), "boletim de urna")
                blob = doc.tobytes()
                doc.close()
                aberto = robo.fitz.open(stream=blob, filetype="pdf")
                texto = aberto[0].get_text()
                pix = aberto[0].get_pixmap(dpi=72)
                aberto.close()
                qrs = robo.ler_qrs(img)
                rosto = robo.tem_rosto(img)
                sys.stdout.buffer.write((json.dumps({
                    "eco": item, "texto": len(texto), "pix": pix.w, "qrs": len(qrs), "rosto": bool(rosto),
                }) + "\\n").encode())
                sys.stdout.buffer.flush()
        ''') % os.path.dirname(os.path.abspath(robo.__file__))
        with tempfile.NamedTemporaryFile('w', suffix='.py', delete=False) as tmp:
            tmp.write(nativo)
            nome = tmp.name
        try:
            argv = [sys.executable, '-u', nome]
            itens = ['foto-1', 'foto-2', 'BOOM', 'foto-3']
            saida = robo.mapear_isolado(itens, argv, trabalhadores=2, timeout=60)
        finally:
            os.unlink(nome)
        por_item = {item: (estado, obj, codigo) for item, estado, obj, codigo in saida}
        self.assertEqual(por_item['BOOM'][0], 'falha_nativa')
        self.assertEqual(por_item['BOOM'][2], -signal.SIGSEGV)
        for item in ('foto-1', 'foto-2', 'foto-3'):
            estado, obj, _ = por_item[item]
            self.assertEqual(estado, 'ok', item)
            self.assertGreater(obj['pix'], 0)
            self.assertGreater(obj['texto'], 0)
            self.assertIn('rosto', obj)

    def test_resultado_falha_e_cacheavel(self):
        bruto = robo.resultado_falha('falha_nativa')
        self.assertEqual(json.loads(json.dumps(bruto)), bruto)
        self.assertEqual(bruto['v'], robo.VERSAO)
        self.assertEqual(bruto['qr'], [])
        self.assertNotIn('id', bruto)


if __name__ == '__main__':
    unittest.main()
