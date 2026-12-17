// Validates PPTX packages with the Open XML SDK's OpenXmlValidator.
// Usage: oxml-validate FILE.pptx [FILE.pptx ...]
// Prints one JSON object per line: either a finding
//   {"file","version","part","path","id","type","description"}
// or, once per file and version, a marker {"file","version","done":true,"errors":N}
// or {"file","version":null,"open_error":"..."} when the package cannot be opened.
// Exit status: 0 when the tool ran (findings or not), 2 on usage error.
using System.Text.Json;
using DocumentFormat.OpenXml;
using DocumentFormat.OpenXml.Packaging;
using DocumentFormat.OpenXml.Validation;

if (args.Length == 0)
{
    Console.Error.WriteLine("usage: oxml-validate FILE.pptx [FILE.pptx ...]");
    return 2;
}

FileFormatVersions[] versions =
{
    FileFormatVersions.Office2016, FileFormatVersions.Office2019, FileFormatVersions.Microsoft365,
};

foreach (string file in args)
{
    try
    {
        using PresentationDocument document = PresentationDocument.Open(file, false);
        foreach (FileFormatVersions version in versions)
        {
            OpenXmlValidator validator = new(version) { MaxNumberOfErrors = 0 };
            int count = 0;
            foreach (ValidationErrorInfo error in validator.Validate(document))
            {
                count++;
                Emit(new Dictionary<string, object?>
                {
                    ["file"] = file,
                    ["version"] = version.ToString(),
                    ["part"] = error.Part?.Uri.ToString(),
                    ["path"] = error.Path?.XPath,
                    ["id"] = error.Id,
                    ["type"] = error.ErrorType.ToString(),
                    ["description"] = error.Description,
                });
            }
            Emit(new Dictionary<string, object?>
            {
                ["file"] = file, ["version"] = version.ToString(), ["done"] = true, ["errors"] = count,
            });
        }
    }
    catch (Exception error)
    {
        Emit(new Dictionary<string, object?>
        {
            ["file"] = file, ["version"] = null, ["open_error"] = error.GetType().Name + ": " + error.Message,
        });
    }
}
return 0;

static void Emit(Dictionary<string, object?> row) => Console.WriteLine(JsonSerializer.Serialize(row));
