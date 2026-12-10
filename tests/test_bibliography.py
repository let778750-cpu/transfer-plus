import unittest
from pathlib import Path
import sys
import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
try:
    from rmb.bibliography import bibliography_regions, protect_bibliography
except ModuleNotFoundError:
    from bibliography import bibliography_regions, protect_bibliography


def write(page, x, y, text, heading=False):
    page.insert_text((x, y), text, fontname="hebo" if heading else "helv",
                     fontsize=12 if heading else 10)


def selected(doc):
    regions = bibliography_regions(doc)
    return [" ".join(doc[i].get_textbox(r).replace("\n", " ") for r in regions.get(i, ()))
            for i in range(len(doc))]


class BibliographyTests(unittest.TestCase):
    def test_green_boundary_and_same_page_appendix(self):
        with fitz.open() as doc:
            p = doc.new_page()
            write(p,42,85,"See [1] and [2] for a discussion.")
            write(p,42,133,"VI. References",True)
            write(p,42,157,"[1] A. Doe, Journal of Parsing (2017).")
            write(p,42,177,"[2] B. Du, Proceedings of Testing (2018).")
            write(p,42,214,"Appendix A. Models",True)
            write(p,42,235,"Our additional result cites Doe [1].")
            text, = selected(doc)
            self.assertIn("VI. References",text)
            self.assertIn("[2] B. Du",text)
            self.assertNotIn("discussion",text)
            self.assertNotIn("Appendix",text)
            self.assertNotIn("additional",text)

    def test_reading_order_and_heading_in_the_other_column(self):
        with fitz.open() as doc:
            p=doc.new_page(width=550,height=580)
            # Write right column first, as in a PDF with unordered content streams.
            for y, line in [(70,"[3] F. Ross, Journal of Advanced Testing (2016)."),
                            (85,"[4] G. Lee, Proceedings of Signal Testing (2017)."),
                            (106,"Acknowledgements"),(127,"We thank all study participants.")]:
                write(p,285,y,line,line=="Acknowledgements")
            for y, line in [(70,"Here we describe the original experimental setup."),
                            (85,"Our analysis refers to both [2] and [3]."),
                            (108,"References"),(130,"[1] A. Doe, A study in optical flow (2000)."),
                            (145,"[2] E. Lee, An independent validation (2011).")]:
                write(p,38,y,line,line=="References")
            text,=selected(doc)
            self.assertIn("[3] F. Ross",text)
            self.assertIn("[2] E. Lee",text)
            self.assertNotIn("experimental setup",text)
            self.assertNotIn("participants",text)

    def test_repeated_headers_and_unnumbered_continuation(self):
        with fitz.open() as doc:
            for n in range(3):
                p=doc.new_page(width=540,height=650)
                write(p,45,28,"Journal of Examples")
                if n==0:
                    write(p,45,85,"Bibliography",True)
                    write(p,45,105,"Allen, J. (2021). Research on matching. Journal 4, 17.")
                    write(p,45,125,"Hill, M. (2022). Geometry of the")
                elif n==1:
                    write(p,45,75,"algorithm. Proceedings of Example Research, pp. 88-94.")
                    write(p,45,95,"Knight, J. (2023). An additional test. Journal 5, 8-9.")
                else:
                    write(p,45,77,"Figure 9: Comparison of four experiments.")
                    write(p,45,105,"These are supporting results for the sensitivity analysis.")
            s=selected(doc)
            self.assertIn("Allen, J.",s[0])
            self.assertIn("algorithm.",s[1])
            self.assertNotIn("Journal of Examples"," ".join(s))
            self.assertEqual(s[2],"")

    def test_full_names_without_initials_on_a_reference_continuation_page(self):
        with fitz.open() as doc:
            p=doc.new_page()
            write(p,50,90,"References",True)
            write(p,50,112,"[1] J. Doe. Journal of Examples (2020).")
            p=doc.new_page()
            write(p,50,75,"Adam Jones, Julie Wood, and Chris Young. 2020.")
            write(p,50,90,"Fast scientific translation. In ACL.")
            write(p,50,112,"Robert Nash, Jason Dale, and Megan Owens. 2022.")
            write(p,50,130,"Computational analysis. In ACL.")
            self.assertIn("Computational analysis",selected(doc)[1])

    def test_reference_word_and_citations_in_prose_do_not_start_a_list(self):
        with fitz.open() as doc:
            p=doc.new_page()
            write(p,35,60,"References",True)
            write(p,35,85,"Abstract",True)
            write(p,35,120,"We cite [1] (2022) and [2] for comparison.")
            write(p,35,150,"References ...................................... 19")
            self.assertEqual(selected(doc),[""])

    def test_numbered_explanatory_note_in_mixed_section_remains_translatable(self):
        with fitz.open() as doc:
            p=doc.new_page()
            write(p,42,80,"References and Notes",True)
            write(p,42,105,"1. A. Harris, Journal of Examples, pp. 4-5 (2022).")
            write(p,42,156,"2. The samples were collected in 2022. We retained all observations.")
            write(p,42,198,"3. P. Zhang, Computational Methods. Science (2018).")
            text,=selected(doc)
            self.assertIn("References and Notes",text)
            self.assertIn("Harris",text)
            self.assertIn("Computational Methods",text)
            self.assertNotIn("samples were collected",text)

    def test_three_numbered_standalone_references_without_heading(self):
        with fitz.open() as doc:
            p=doc.new_page()
            write(p,35,100,"Ordinary prose before the list.")
            for j in range(1,4):
                write(p,35,150+20*j,f"[{j}] J. Black. Study {j}. Journal of examples (2020).")
            write(p,35,270,"Data availability",True)
            write(p,35,300,"The source tables are available upon request.")
            s,=selected(doc)
            self.assertIn("Study 1",s)
            self.assertIn("Study 3",s)
            self.assertNotIn("Ordinary",s)
            self.assertNotIn("tables",s)

    def test_numbered_steps_do_not_look_like_references(self):
        with fitz.open() as doc:
            p=doc.new_page()
            for j in range(1,4):
                write(p,35,130+20*j,f"{j}. Run experiment {j} on trial groups in 2024.")
            self.assertEqual(selected(doc),[""])

    def test_vector_model_class_is_separate_from_the_source_text(self):
        from types import SimpleNamespace
        with fitz.open() as doc:
            page=doc.new_page()
            write(page,45,60,"References",True)
            write(page,45,90,"[1] Smith, J. 2022. A title. Journal of Testing.")
            write(page,45,108,"[2] J. Doe. Example. Conference report (2018).")
            projection=SimpleNamespace(page_number=0)
            layout=SimpleNamespace(names={0:"plain text"},boxes=[])
            model=SimpleNamespace(handle_document=lambda *args: iter([(projection,layout)]))
            areas={}
            protect_bibliography(model,areas)
            list(model.handle_document([projection],doc,None,None))
            self.assertTrue(areas[0])
            self.assertEqual(layout.names[1],"protected_bibliography")
            self.assertEqual(len(layout.boxes),len(areas[0]))
