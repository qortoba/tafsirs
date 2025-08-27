import sqlite3
import os
import re
import hashlib
import argparse
from pathlib import Path
from bs4 import BeautifulSoup, NavigableString


class TafsirToSQLiteConverter:
    """Converts Tafsir XML files to SQLite database with optimized schema."""
    
    def __init__(self, input_dir, output_db_path, tafsir_name="alrazy", output_mode="markup"):
        """
        Initialize the converter.
        
        Args:
            input_dir: Directory containing XML files
            output_db_path: Path to output SQLite database
            tafsir_name: Name of the tafsir (default: alrazy)
            output_mode: Either "markup" or "html"
        """
        self.input_dir = Path(input_dir)
        self.output_db_path = output_db_path
        self.tafsir_name = tafsir_name
        self.output_mode = output_mode
        self.conn = None

    def create_database(self):
        """Create SQLite database with optimized schema."""
        if os.path.exists(self.output_db_path):
            os.remove(self.output_db_path)

        self.conn = sqlite3.connect(self.output_db_path)
        cursor = self.conn.cursor()

        # Create normalized tables for memory efficiency
        self._create_core_tables(cursor)
        
        if self.output_mode == "markup":
            self._create_markup_schema(cursor)
        else:
            self._create_html_schema(cursor)

        self.conn.commit()
        print(f"Database created successfully with memory-optimized schema ({self.output_mode} mode)")

    def _create_core_tables(self, cursor):
        """Create the core normalized tables."""
        cursor.execute("""
            CREATE TABLE tafsir_texts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL UNIQUE,
                text_hash TEXT NOT NULL UNIQUE
            )
        """)

        cursor.execute("""
            CREATE TABLE verse_tafsir_map (
                sura INTEGER NOT NULL,
                ayah INTEGER NOT NULL,
                tafsir_id INTEGER NOT NULL,
                PRIMARY KEY (sura, ayah),
                FOREIGN KEY (tafsir_id) REFERENCES tafsir_texts(id)
            )
        """)

    def _create_markup_schema(self, cursor):
        """Create schema specific to markup mode."""
        cursor.execute("""
            CREATE VIEW verses AS
            SELECT
                vtm.sura,
                vtm.ayah,
                tt.text
            FROM verse_tafsir_map vtm
            JOIN tafsir_texts tt ON vtm.tafsir_id = tt.id
        """)

        cursor.execute("""
            CREATE TABLE properties (
                property TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        # Insert required properties
        cursor.execute("INSERT INTO properties (property, value) VALUES ('schema_version', '5')")
        cursor.execute("INSERT INTO properties (property, value) VALUES ('text_version', '1')")

    def _create_html_schema(self, cursor):
        """Create schema specific to HTML mode."""
        cursor.execute("""
            CREATE VIEW content AS
            SELECT
                ROW_NUMBER() OVER (ORDER BY vtm.sura, vtm.ayah) AS id,
                vtm.sura AS sura,
                vtm.ayah AS aya,
                tt.text AS text
            FROM verse_tafsir_map vtm
            JOIN tafsir_texts tt ON vtm.tafsir_id = tt.id
        """)

    def parse_verse_range(self, data_verse):
        """
        Parse verse range from data-verse attribute.
        
        Args:
            data_verse: String like "2:97-100" or "2:1"
            
        Returns:
            List of tuples (sura, verse)
        """
        if not data_verse:
            return []

        # Handle ranges like "2:97-100"
        if '-' in data_verse and ':' in data_verse:
            sura_verse, end_verse = data_verse.split('-')
            sura, start_verse = sura_verse.split(':')
            sura = int(sura)
            start_verse = int(start_verse)
            end_verse = int(end_verse)
            return [(sura, verse) for verse in range(start_verse, end_verse + 1)]

        # Handle single verses like "2:1"
        elif ':' in data_verse:
            sura, verse = data_verse.split(':')
            return [(int(sura), int(verse))]

        return []

    def extract_verse_text(self, verse_span, data_verse=None):
        """
        Extract clean verse text from span.vo elements with ayah separation.
        
        Args:
            verse_span: BeautifulSoup element containing verse
            data_verse: Optional verse reference string
            
        Returns:
            Formatted verse text string
        """
        if not verse_span:
            return ""

        verse_parts = []

        # Look for span.v elements that contain the actual verse text
        v_spans = verse_span.find_all('span', class_='v')

        for v_span in v_spans:
            # Get the verse reference from data-v attribute
            data_v = v_span.get('data-v', '')
            verse_text = v_span.get_text(strip=True)

            if data_v and verse_text:
                # Extract ayah number from data-v (e.g., "2:1" -> "1")
                if ':' in data_v:
                    ayah_num = data_v.split(':')[1]
                    verse_parts.append(f"{verse_text} ({ayah_num})")
                else:
                    verse_parts.append(verse_text)
            elif verse_text:
                verse_parts.append(verse_text)

        # If no span.v found, get all text and clean up brackets
        if not verse_parts:
            verse_text = verse_span.get_text(strip=True)
            verse_text = self._add_verse_brackets(
                verse_text.replace('﴿', '').replace('﴾', '').strip()
            )
            if data_verse:
                return f"{verse_text} [{data_verse}]"
            return verse_text

        # Join all verse parts with spaces and add reference
        combined_text = self._add_verse_brackets(' '.join(verse_parts))
        if data_verse:
            combined_text += f" [{data_verse}]"

        return combined_text

    def _add_verse_brackets(self, verse_text):
        """Add Arabic verse brackets around text."""
        if verse_text:
            return f"﴿{verse_text}﴾"
        return ""

    def convert_html_to_markup(self, element, is_paragraph=False):
        """
        Convert HTML elements to custom markup format.
        
        Args:
            element: BeautifulSoup element to convert
            is_paragraph: Whether this is being processed as a paragraph
            
        Returns:
            Converted markup string
        """
        if isinstance(element, NavigableString):
            return str(element)

        result = ""

        # Handle paragraph elements
        if element.name == 'p':
            content = ""
            for child in element.children:
                content += self.convert_html_to_markup(child)

            if self.output_mode == "markup":
                return content.strip()  # Will be joined with \n later
            else:
                return f"<p>{content.strip()}</p>"
                
        elif element.name == 'span' and 'vo' in element.get('class', []):
            # Handle verse spans within tafsir - extract with ayah numbers
            data_verse = self._extract_verse_reference(element)
            return self.extract_verse_text(element, data_verse)

        # Process children
        for child in element.children:
            if isinstance(child, NavigableString):
                result += str(child)
            elif child.name == 'p':
                # Handle paragraphs recursively
                result += self.convert_html_to_markup(child, is_paragraph=True)
            elif child.name == 'a' and 'vn' in child.get('class', []):
                # Handle verse number links - convert to short numeric references
                result += self._process_verse_link(child)
            else:
                # Recursively process other elements
                result += self.convert_html_to_markup(child)

        return result

    def _extract_verse_reference(self, element):
        """Extract verse reference from element containing verse links."""
        data_verse = ""
        ayas = element.find_all("a", recursive=False)
        
        if not ayas:
            return data_verse

        first_aya = ayas[0].get('href', '')
        last_aya = ayas[-1].get('href', '')

        if '/quran/' in first_aya and '/quran/' in last_aya:
            # Extract verse reference from href like "/quran/2/1"
            first_parts = first_aya.split('/')
            last_parts = last_aya.split('/')
            
            if len(first_parts) >= 4 and len(last_parts) >= 4:
                sura = first_parts[-2]
                start_ayah = first_parts[-1]
                end_ayah = last_parts[-1]
                
                if start_ayah != end_ayah:
                    data_verse = f"{sura} : {start_ayah}-{end_ayah}"
                else:
                    data_verse = f"{sura} : {start_ayah}"

        return data_verse

    def _process_verse_link(self, link_element):
        """Process verse number links and convert to numeric references."""
        href = link_element.get('href', '')
        
        if '/quran/' in href:
            # Extract verse reference from href like "/quran/2/1"
            parts = href.split('/')
            if len(parts) >= 4:
                ayah = parts[-1]
                return f" ({ayah}) "
        
        # If no href or not a verse link, just get the text
        return link_element.get_text()

    def clean_tafsir_text(self, tafsir_element):
        """
        Extract and clean tafsir text from div.tafsir with paragraph handling.
        
        Args:
            tafsir_element: BeautifulSoup element containing tafsir text
            
        Returns:
            Cleaned tafsir text string
        """
        if not tafsir_element:
            return ""

        if self.output_mode == "markup":
            text = self._extract_markup_text(tafsir_element)
        else:
            text = self._extract_html_text(tafsir_element)

        # Remove any remaining HTML tags except <p>
        text = re.sub(r'<(?!/?p\b)[^>]+>', '', text)
        return text

    def _extract_markup_text(self, tafsir_element):
        """Extract text for markup mode with paragraph handling."""
        paragraphs = []
        p_elements = tafsir_element.find_all('p')

        if p_elements:
            for p in p_elements:
                p_text = self.convert_html_to_markup(p).strip()
                if p_text:
                    paragraphs.append(p_text)
            return '\n'.join(paragraphs)
        else:
            # If no paragraphs, treat entire content as one block
            text = self.convert_html_to_markup(tafsir_element)
            return re.sub(r'\s+', ' ', text).strip()

    def _extract_html_text(self, tafsir_element):
        """Extract text for HTML mode preserving <p> tags."""
        return self.convert_html_to_markup(tafsir_element)

    def get_or_create_tafsir_text(self, text):
        """
        Get existing tafsir text ID or create new one.
        
        Args:
            text: Tafsir text to store or retrieve
            
        Returns:
            Integer ID of the text record
        """
        cursor = self.conn.cursor()

        # Create hash for efficient lookup
        text_hash = hashlib.md5(text.encode('utf-8')).hexdigest()

        # Check if text already exists
        cursor.execute("SELECT id FROM tafsir_texts WHERE text_hash = ?", (text_hash,))
        result = cursor.fetchone()

        if result:
            return result[0]

        # Insert new text
        cursor.execute(
            "INSERT INTO tafsir_texts (text, text_hash) VALUES (?, ?)",
            (text, text_hash)
        )
        return cursor.lastrowid

    def process_xml_file(self, xml_file_path):
        """
        Process a single XML file and extract tafsir data.
        
        Args:
            xml_file_path: Path to the XML file to process
            
        Returns:
            List of tuples (sura, ayah, tafsir_id)
        """
        print(f"Processing file: {xml_file_path}")

        try:
            with open(xml_file_path, 'r', encoding='utf-8') as file:
                content = file.read()
        except Exception as e:
            print(f"Error reading file {xml_file_path}: {e}")
            return []

        # Parse HTML/XML
        soup = BeautifulSoup(content, 'html.parser')

        # Find all verse-tafsir divs
        verse_tafsir_divs = soup.find_all('div', class_='verse-tafsir')
        tafsir_entries = []

        for div in verse_tafsir_divs:
            entry = self._process_verse_tafsir_div(div)
            if entry:
                tafsir_entries.extend(entry)

        return tafsir_entries

    def _process_verse_tafsir_div(self, div):
        """Process a single verse-tafsir div element."""
        data_verse = div.get('data-verse')
        if not data_verse:
            return None

        # Extract verse text from span.vo
        verse_span = div.find('span', class_='vo')
        verse_text = self.extract_verse_text(verse_span, data_verse.replace(':', ' : '))

        # Find the tafsir content - ONLY process div.tafsir
        tafsir_div = div.find('div', class_='tafsir')
        if not tafsir_div:
            return None

        tafsir_text = self.clean_tafsir_text(tafsir_div)

        if not tafsir_text.strip():
            return None

        # Combine verse text with tafsir text using new format
        combined_text = self._combine_verse_and_tafsir(verse_text, tafsir_text)

        # Get or create tafsir text ID
        tafsir_id = self.get_or_create_tafsir_text(combined_text)

        # Parse verse range and create mapping entries
        verse_pairs = self.parse_verse_range(data_verse)
        return [(sura, ayah, tafsir_id) for sura, ayah in verse_pairs]

    def _combine_verse_and_tafsir(self, verse_text, tafsir_text):
        """Combine verse text with tafsir text according to output mode."""
        if verse_text:
            if self.output_mode == "markup":
                # Markup mode: verse text + newline + tafsir text
                return f"{verse_text}\n{tafsir_text}"
            else:
                # HTML mode: <p>verse text</p> + tafsir text
                return f"<p>{verse_text}</p>{tafsir_text}"
        else:
            return tafsir_text

    def convert_directory(self):
        """Convert all XML files in the directory."""
        if not self.input_dir.exists():
            print(f"Error: Input directory {self.input_dir} does not exist")
            return

        # Find all XML files
        xml_files = self._find_xml_files()

        if not xml_files:
            print(f"No XML files found in {self.input_dir}")
            return

        print(f"Found {len(xml_files)} XML files")

        # Process all files
        cursor = self.conn.cursor()
        total_verses = 0

        for xml_file in sorted(xml_files):
            tafsir_entries = self.process_xml_file(xml_file)

            # Insert verse mappings
            for sura, ayah, tafsir_id in tafsir_entries:
                cursor.execute(
                    "INSERT OR REPLACE INTO verse_tafsir_map (sura, ayah, tafsir_id) VALUES (?, ?, ?)",
                    (sura, ayah, tafsir_id)
                )
                total_verses += 1

        # Get count of unique texts
        cursor.execute("SELECT COUNT(*) FROM tafsir_texts")
        unique_texts = cursor.fetchone()[0]

        self.conn.commit()
        self._print_conversion_summary(total_verses, unique_texts)

    def _find_xml_files(self):
        """Find XML files in the input directory."""
        xml_files = list(self.input_dir.glob(f"{self.tafsir_name}_*.xml"))
        
        if not xml_files:
            xml_files = list(self.input_dir.glob("*.xml"))
            
        return xml_files

    def _print_conversion_summary(self, total_verses, unique_texts):
        """Print summary of conversion results."""
        print(f"Conversion complete!")
        print(f"Inserted {total_verses} verse mappings")
        print(f"Stored {unique_texts} unique tafsir texts")
        print(f"Memory savings: {total_verses - unique_texts} duplicate texts avoided")

    def close(self):
        """Close database connection."""
        if self.conn:
            self.conn.close()

    def convert_all_tafsirs(self, base_content_dir, output_base_dir):
        """
        Convert all available tafsirs to SQLite databases in both modes.
        
        Args:
            base_content_dir: Base directory containing tafsir subdirectories
            output_base_dir: Base directory for output databases
        """
        base_content_path = Path(base_content_dir)
        output_base_path = Path(output_base_dir)

        if not base_content_path.exists():
            print(f"Error: Content directory {base_content_path} does not exist")
            return

        # Create output directory if it doesn't exist
        output_base_path.mkdir(parents=True, exist_ok=True)

        # Find all tafsir directories
        tafsir_dirs = self._find_tafsir_directories(base_content_path)

        if not tafsir_dirs:
            print(f"No tafsir directories found in {base_content_path}")
            return

        print(f"Found {len(tafsir_dirs)} tafsir directories: {[d.name for d in tafsir_dirs]}")

        # Process each tafsir in both modes
        modes = ['markup', 'html']
        
        for tafsir_dir in sorted(tafsir_dirs):
            self._process_tafsir_directory(tafsir_dir, output_base_path, modes)

        print(f"\n=== Batch conversion complete ===")
        print(f"Output databases saved to: {output_base_path}")

    def _find_tafsir_directories(self, base_content_path):
        """Find all tafsir directories in the base content directory."""
        return [d for d in base_content_path.iterdir() 
                if d.is_dir() and not d.name.startswith('.')]

    def _process_tafsir_directory(self, tafsir_dir, output_base_path, modes):
        """Process a single tafsir directory in all specified modes."""
        tafsir_name = tafsir_dir.name
        print(f"\n=== Processing tafsir: {tafsir_name} ===")

        # Check if directory contains XML files
        xml_files = list(tafsir_dir.glob("*.xml"))
        if not xml_files:
            print(f"No XML files found in {tafsir_dir}, skipping...")
            return

        for mode in modes:
            self._convert_tafsir_in_mode(tafsir_dir, tafsir_name, output_base_path, mode)

    def _convert_tafsir_in_mode(self, tafsir_dir, tafsir_name, output_base_path, mode):
        """Convert a single tafsir in a specific mode."""
        print(f"\nConverting {tafsir_name} in {mode} mode...")

        # Set up paths and converter for this tafsir/mode combination
        output_db_path = output_base_path / f"{tafsir_name}_{mode}.db"

        # Create a new converter instance for this conversion
        converter = TafsirToSQLiteConverter(
            input_dir=tafsir_dir,
            output_db_path=str(output_db_path),
            tafsir_name=tafsir_name,
            output_mode=mode
        )

        try:
            converter.create_database()
            converter.convert_directory()
            print(f"✓ Successfully created {output_db_path}")
        except Exception as e:
            print(f"✗ Error converting {tafsir_name} in {mode} mode: {e}")
        finally:
            converter.close()


def main():
    """Main function to handle command line arguments and run conversion."""
    parser = argparse.ArgumentParser(
        description='Convert Tafsir XML files to SQLite database'
    )
    
    parser.add_argument(
        'input_dir',
        help='Input directory containing XML files or base content directory for batch mode'
    )
    
    parser.add_argument(
        'output_db',
        help='Output SQLite database file path or output directory for batch mode'
    )
    
    parser.add_argument(
        '--tafsir', 
        default='alrazy',
        help='Tafsir name (default: alrazy)'
    )
    
    parser.add_argument(
        '--mode', 
        choices=['markup', 'html'], 
        default='markup',
        help='Output mode: markup (verses view + properties) or html (content view only)'
    )
    
    parser.add_argument(
        '--batch', 
        action='store_true',
        help='Batch mode: convert all tafsirs found in input_dir to output_db directory'
    )

    args = parser.parse_args()

    if args.batch:
        # Use a dummy converter instance just to call the batch method
        converter = TafsirToSQLiteConverter(".", "dummy.db")
        converter.convert_all_tafsirs(args.input_dir, args.output_db)
    else:
        # Single tafsir conversion (existing functionality)
        converter = TafsirToSQLiteConverter(
            args.input_dir, 
            args.output_db,
            args.tafsir, 
            args.mode
        )
        
        try:
            converter.create_database()
            converter.convert_directory()
            print(f"Database created successfully at: {args.output_db}")
        except Exception as e:
            print(f"Error during conversion: {e}")
        finally:
            converter.close()


if __name__ == "__main__":
    main()

