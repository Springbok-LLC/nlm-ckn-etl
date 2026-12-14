package gov.nih.nlm;

import com.arangodb.entity.BaseDocument;
import org.apache.jena.graph.Node;
import org.apache.jena.graph.NodeFactory;
import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ResultsGraphBuilderTest {

    private static final Path TEST_DATA_DIR = Paths.get(System.getProperty("user.dir"))
            .resolve("src/test/data/tuples");

    @Test
    void readJsonFile_validTriples() throws IOException {
        ArrayList<ArrayList<Node>> tuples = ResultsGraphBuilder.readJsonFile(
                TEST_DATA_DIR.resolve("test-triples.json").toString());

        // File contains 3 triples and 1 quadruple = 4 tuples total
        assertEquals(4, tuples.size());

        // First tuple is a triple with all URIs
        ArrayList<Node> triple = tuples.get(0);
        assertEquals(3, triple.size());
        assertTrue(triple.get(0).isURI());
        assertTrue(triple.get(1).isURI());
        assertTrue(triple.get(2).isURI());

        // Third tuple is a triple with a literal object
        ArrayList<Node> literalTriple = tuples.get(2);
        assertEquals(3, literalTriple.size());
        assertTrue(literalTriple.get(0).isURI());
        assertTrue(literalTriple.get(1).isURI());
        assertTrue(literalTriple.get(2).isLiteral());
        assertEquals("macrophage", literalTriple.get(2).getLiteralValue().toString());
    }

    @Test
    void readJsonFile_validQuadruples() throws IOException {
        ArrayList<ArrayList<Node>> tuples = ResultsGraphBuilder.readJsonFile(
                TEST_DATA_DIR.resolve("test-triples.json").toString());

        // Fourth tuple is a quadruple
        ArrayList<Node> quadruple = tuples.get(3);
        assertEquals(4, quadruple.size());
        assertTrue(quadruple.get(0).isURI());
        assertTrue(quadruple.get(1).isURI());
        assertTrue(quadruple.get(2).isURI());
        assertTrue(quadruple.get(3).isLiteral());
    }

    @Test
    void readJsonFile_invalidTriple() {
        IOException ex = assertThrows(IOException.class, () ->
                ResultsGraphBuilder.readJsonFile(
                        TEST_DATA_DIR.resolve("test-invalid.json").toString()));
        assertTrue(ex.getMessage().contains("Invalid triple"));
    }

    @Test
    void readJsonFile_missingFile() {
        assertThrows(IOException.class, () ->
                ResultsGraphBuilder.readJsonFile(
                        TEST_DATA_DIR.resolve("nonexistent.json").toString()));
    }

    @Test
    void readJsonFile_invalidJson() throws IOException {
        // Create a temp file with invalid JSON
        Path tempFile = java.nio.file.Files.createTempFile("test-invalid", ".json");
        java.nio.file.Files.writeString(tempFile, "not valid json");
        try {
            assertThrows(IOException.class, () ->
                    ResultsGraphBuilder.readJsonFile(tempFile.toString()));
        } finally {
            java.nio.file.Files.deleteIfExists(tempFile);
        }
    }

    @Test
    void updateVertices_keepsEverySynonymButOnlyTheLastLabel() {
        String cell = "http://purl.obolibrary.org/obo/CL_0000001";
        String rdf = "http://www.w3.org/1999/02/22-rdf-syntax-ns#";
        ArrayList<ArrayList<Node>> tuples = new ArrayList<>();
        for (String[] t : new String[][]{{"exact_synonym", "KL-6"}, {"exact_synonym", "Insulin, human"},
                {"exact_synonym", "kl-6"}, {"label", "first"}, {"label", "last"}}) {
            tuples.add(new ArrayList<>(List.of(NodeFactory.createURI(cell), NodeFactory.createURI(rdf + t[0]),
                    NodeFactory.createLiteral(t[1]))));
        }
        BaseDocument doc = new BaseDocument("0000001");
        Map<String, Map<String, BaseDocument>> vertices = new HashMap<>(Map.of("CL", new HashMap<>(Map.of("0000001", doc))));

        ResultsGraphBuilder.updateVertices(tuples, Map.of(), vertices);

        assertEquals(List.of("KL-6", "Insulin, human"), doc.getAttribute("exact_synonym"));
        assertEquals("last", doc.getAttribute("label"));
    }
}
