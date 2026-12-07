#include "publication_capture.hpp"
#include <gtest/gtest.h>
#include <filesystem>
#include <iterator>

namespace {
using stratadrive::m12::PublicationCapture;
class PublicationTest : public ::testing::Test {
protected:
    std::filesystem::path folder;
    std::string prefix;
    void SetUp() override {
        auto pattern=(std::filesystem::temp_directory_path()/"m12-publication-XXXXXX").string();
        ASSERT_NE(mkdtemp(pattern.data()), nullptr);
        folder=pattern;
        prefix=(folder/"native").string();
    }
    void TearDown() override {std::filesystem::remove_all(folder);}
    std::string summary() const {
        std::ifstream in(prefix+"-recording.json");
        return {std::istreambuf_iterator<char>(in),std::istreambuf_iterator<char>()};
    }
};

TEST_F(PublicationTest, RuntimeSkipsExportAndCountsEligibleSequences) {
    PublicationCapture writer(prefix,"runtime",true);
    EXPECT_FALSE(writer.timing());
    writer.observe({1,2,3,0,0});
    writer.finish(prefix);
    EXPECT_FALSE(std::filesystem::exists(prefix+"-publication.csv"));
    EXPECT_NE(summary().find("\"publication_omitted\":1"),std::string::npos);
}
TEST_F(PublicationTest, AuditExportsOriginalFieldsInOrder) {
    PublicationCapture writer(prefix,"audit",true);
    writer.observe({1,2,3,4,5});
    writer.observe({3,5,6,7,8});
    writer.finish(prefix);
    std::ifstream in(prefix+"-publication.csv");
    std::string row;std::getline(in,row);
    ASSERT_TRUE(std::getline(in,row)); EXPECT_EQ(row,"1,2,3,4,5");
    ASSERT_TRUE(std::getline(in,row)); EXPECT_EQ(row,"3,5,6,7,8");
    EXPECT_FALSE(std::getline(in,row));
    EXPECT_NE(summary().find("\"publication_omitted\":0"),std::string::npos);
}
TEST_F(PublicationTest, DebugReportsUnavailableSinkAndAuditRejectsIt) {
    std::filesystem::create_directory(prefix+"-publication.csv");
    EXPECT_THROW(PublicationCapture(prefix,"audit",true),std::ios_base::failure);
    PublicationCapture writer(prefix,"debug",true);
    writer.observe({1,2,3,4,5});
    writer.finish(prefix);
    EXPECT_NE(summary().find("\"publication_omitted\":1"),std::string::npos);
    EXPECT_NE(summary().find("\"writer_failed\":true"),std::string::npos);
}
TEST_F(PublicationTest, FlushFailureLimitsDebugAndInvalidatesAudit) {
    std::filesystem::create_symlink("/dev/full",prefix+"-publication.csv");
    PublicationCapture debug(prefix,"debug",true);
    debug.observe({1,2,3,4,5});
    debug.finish(prefix);
    EXPECT_NE(summary().find("\"writer_failed\":true"),std::string::npos);
    PublicationCapture audit(prefix,"audit",true);
    audit.observe({1,2,3,4,5});
    EXPECT_THROW(audit.finish(prefix),std::runtime_error);
}
}
